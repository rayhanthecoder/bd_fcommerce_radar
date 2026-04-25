"""
Marketplace Review Quality Analyzer
=====================================
Analyzes Daraz and Rokomari customer reviews via AI + rule-based fallback.
Produces quality_score (0-100) and RTO risk level.

Fixes from review:
  - httpx client managed via async context manager (no resource leak)
  - quality_score formula rebalanced (symmetric around 50 baseline)
  - Rokomari relevance guard: if < 3 reviews, score is excluded from average
  - _ai_classify_batch uses the shared client, not a new one per call
  - _build_alert handles "scam" and "fake_product" as auto-high-RTO signals
    regardless of review count
"""

import re
import json
import httpx
from typing import Dict, List, Optional
from loguru import logger
from config import OLLAMA_HOST, OLLAMA_MODEL


# ── Negative quality signal patterns ──────────────────────

_QUALITY_ISSUES = {
    "fake_product":    re.compile(r"নকল|fake|ভুয়া|duplicate|imitation|copy product",            re.I),
    "bad_quality":     re.compile(r"বাজে|খারাপ|নিম্নমান|low quality|worst|terrible|horrible",    re.I),
    "battery_issue":   re.compile(r"ব্যাটারি নেই|battery নেই|charge হয় না|charge dhore na",     re.I),
    "size_issue":      re.compile(r"size ঠিক নেই|size mismatch|ছোট|বড়|size problem|fitting নেই", re.I),
    "delivery_damage": re.compile(r"ভাঙা|নষ্ট|damaged|broken|crushed|dented",                    re.I),
    "scam":            re.compile(r"প্রতারণা|scam|ঠকাই|টাকা নিয়ে|মিথ্যা|false advertising",    re.I),
    "rto_return":      re.compile(r"ফেরত|return|refund|রিটার্ন|ফেরত দিয়েছি|ফেরত পাঠাই",        re.I),
    "color_mismatch":  re.compile(r"রং মিলে না|color different|color mismatch|ছবির মতো না",      re.I),
}

_AUTO_HIGH_RTO_ISSUES = frozenset({"fake_product", "scam"})

_POSITIVE_KW = re.compile(
    r"excellent|ভালো|সুন্দর|perfect|অসাধারণ|টেকসই|মজবুত|original|authentic|recommend",
    re.I,
)

_SYSTEM_PROMPT = """\
তুমি একজন বাংলাদেশি ই-কমার্স product quality বিশেষজ্ঞ।
নিচের reviews analyze করে product quality সম্পর্কে জানাও।

প্রতিটি review classify করো:
- positive: ভালো quality, সন্তুষ্ট customer
- negative_quality: খারাপ quality, নকল, ভাঙা
- negative_service: delivery সমস্যা, customer service খারাপ
- neutral: strong opinion নেই

JSON array উত্তর দাও:
[{"intent": "positive", "issue": null, "confidence": 0.9}, ...]
issue: detected সমস্যার নাম অথবা null।
শুধু JSON, কোনো extra text নয়।
"""

# Minimum number of reviews from a source before its score
# contributes to the combined average.  Rokomari is often sparse
# for fashion/electronics niches.
_MIN_REVIEWS_FOR_SCORE = 3


class MarketplaceReviewAnalyzer:
    """
    Use as an async context manager:

        async with MarketplaceReviewAnalyzer() as analyzer:
            result = await analyzer.analyze(reviews, source="daraz")
    """

    def __init__(self):
        self._api_url    = f"{OLLAMA_HOST}/api/chat"
        self._ollama_ok  = True
        self._client: Optional[httpx.AsyncClient] = None

    async def __aenter__(self):
        self._client = httpx.AsyncClient(timeout=60)
        return self

    async def __aexit__(self, *_):
        if self._client:
            await self._client.aclose()
            self._client = None

    # ── Public API ────────────────────────────────────────

    async def analyze(self, reviews: List[str], source: str = "daraz") -> Dict:
        """
        Classify reviews and compute quality_score + RTO risk.

        Args:
            reviews: list of raw review text strings
            source: "daraz" or "rokomari"

        Returns:
            Dict with quality_score, rto_risk, alert_message, etc.
        """
        if not reviews:
            return self._empty_result(source)

        # Step 1: Rule-based pre-filter (fast, no network)
        rule_results = [self._rule_classify(r) for r in reviews]

        # Step 2: AI classification
        ai_results = await self._ai_classify_batch(reviews)

        # Step 3: Merge — AI wins when available, rule-based fills gaps
        classified = []
        for i, review in enumerate(reviews):
            rule = rule_results[i]
            ai   = ai_results[i] if i < len(ai_results) else None

            if ai and isinstance(ai, dict) and ai.get("intent"):
                intent = ai["intent"]
                issue  = ai.get("issue") or rule.get("issue")
                conf   = max(0.0, min(1.0, float(ai.get("confidence", rule["confidence"]))))
            else:
                intent = rule["intent"]
                issue  = rule.get("issue")
                conf   = rule["confidence"]

            classified.append({
                "review":     review[:200],
                "intent":     intent,
                "issue":      issue,
                "confidence": conf,
                "source":     source,
            })

        # Step 4: Aggregate
        total          = len(classified)
        positive_count = sum(1 for c in classified if c["intent"] == "positive")
        neg_quality    = sum(1 for c in classified if c["intent"] == "negative_quality")
        neg_service    = sum(1 for c in classified if c["intent"] == "negative_service")

        issue_counts: Dict[str, int] = {}
        for c in classified:
            if c["issue"]:
                issue_counts[c["issue"]] = issue_counts.get(c["issue"], 0) + 1

        neg_pct = (neg_quality + neg_service) / total * 100
        pos_pct = positive_count / total * 100

        # Step 5: Quality score — symmetric around 50 baseline
        # +0.6 per positive point, -0.6 per negative point
        quality_score = max(0.0, min(100.0, round(
            pos_pct * 0.6 - neg_pct * 0.6 + 50.0,
            1,
        )))

        # Step 6: RTO risk
        # Auto-escalate to HIGH if any trust-destroying issues appear
        has_auto_high = bool(_AUTO_HIGH_RTO_ISSUES & set(issue_counts.keys()))
        neg_quality_ratio = neg_quality / total

        if has_auto_high or neg_quality_ratio >= 0.40:
            rto_risk = "high"
        elif neg_pct >= 25.0:
            rto_risk = "medium"
        else:
            rto_risk = "low"

        alert_message = self._build_alert(rto_risk, issue_counts, neg_pct, source)

        result = {
            "source":             source,
            "total_reviews":      total,
            "quality_score":      quality_score,
            "is_score_reliable":  total >= _MIN_REVIEWS_FOR_SCORE,
            "rto_risk":           rto_risk,
            "alert_message":      alert_message,
            "quality_issues":     issue_counts,
            "positive_count":     positive_count,
            "negative_count":     neg_quality + neg_service,
            "positive_pct":       round(pos_pct, 1),
            "negative_pct":       round(neg_pct, 1),
            "classified_reviews": classified,
        }
        logger.info(
            f"Review analysis ({source}): score={quality_score}, RTO={rto_risk}, "
            f"{neg_pct:.1f}% neg from {total} reviews"
        )
        return result

    # ── Rule-based classifier ─────────────────────────────

    def _rule_classify(self, text: str) -> Dict:
        for issue_name, pattern in _QUALITY_ISSUES.items():
            if pattern.search(text):
                if issue_name in _AUTO_HIGH_RTO_ISSUES:
                    return {"intent": "negative_quality", "issue": issue_name, "confidence": 0.88}
                if issue_name == "rto_return":
                    return {"intent": "negative_service", "issue": issue_name, "confidence": 0.82}
                return {"intent": "negative_quality", "issue": issue_name, "confidence": 0.78}

        if _POSITIVE_KW.search(text):
            return {"intent": "positive", "issue": None, "confidence": 0.75}

        return {"intent": "neutral", "issue": None, "confidence": 0.60}

    # ── AI batch classifier ───────────────────────────────

    async def _ai_classify_batch(self, reviews: List[str], batch_size: int = 5) -> List[Dict]:
        if not self._ollama_ok or self._client is None:
            return []

        all_results: List[Dict] = []

        for i in range(0, len(reviews), batch_size):
            batch    = reviews[i: i + batch_size]
            numbered = "\n".join(f"{j + 1}. {r[:150]}" for j, r in enumerate(batch))
            payload  = {
                "model":    OLLAMA_MODEL,
                "messages": [
                    {"role": "system", "content": _SYSTEM_PROMPT},
                    {"role": "user",   "content": numbered},
                ],
                "stream": False,
                "format": "json",
            }
            try:
                r = await self._client.post(self._api_url, json=payload)
                r.raise_for_status()
                parsed = json.loads(r.json()["message"]["content"])
                if isinstance(parsed, list):
                    all_results.extend(parsed)
                else:
                    all_results.extend([{}] * len(batch))
            except (httpx.ConnectError, httpx.TimeoutException):
                logger.warning("Ollama unreachable for review analysis — rule-based only")
                self._ollama_ok = False
                return []
            except Exception as exc:
                logger.error(f"Review AI batch error: {exc}")
                all_results.extend([{}] * len(batch))

        return all_results

    # ── Alert message builder ─────────────────────────────

    def _build_alert(
        self,
        rto_risk:  str,
        issues:    Dict[str, int],
        neg_pct:   float,
        source:    str,
    ) -> str:
        src_name = "Daraz" if source == "daraz" else "Rokomari"
        if rto_risk == "high":
            issue_list = ", ".join(issues.keys()) if issues else "মান সমস্যা"
            return (
                f"🚨 HIGH RTO RISK — {src_name} reviews-এ মারাত্মক সমস্যা: {issue_list}। "
                f"এই product launch করলে return rate অনেক বেশি হবে।"
            )
        if rto_risk == "medium":
            return (
                f"⚠️ MEDIUM RTO RISK — {src_name}-এ {neg_pct:.0f}% negative review। "
                f"Product launch-এর আগে supplier থেকে sample নিন।"
            )
        return f"✅ LOW RTO RISK — {src_name} reviews mostly positive। Product quality ঠিক আছে।"

    def _empty_result(self, source: str) -> Dict:
        return {
            "source":             source,
            "total_reviews":      0,
            "quality_score":      50.0,
            "is_score_reliable":  False,
            "rto_risk":           "low",
            "alert_message":      "কোনো review পাওয়া যায়নি — manual যাচাই করুন।",
            "quality_issues":     {},
            "positive_count":     0,
            "negative_count":     0,
            "positive_pct":       0.0,
            "negative_pct":       0.0,
            "classified_reviews": [],
        }


def combine_review_scores(
    daraz_result:    Dict,
    rokomari_result: Dict,
) -> tuple[float, str]:
    """
    Combine Daraz and Rokomari review scores into a single quality_score
    and combined RTO risk level.

    Excludes a source's score if it has fewer than _MIN_REVIEWS_FOR_SCORE
    reviews (e.g. Rokomari for fashion niches).

    Returns:
        (combined_quality_score: float, combined_rto_risk: str)
    """
    scores = []
    if daraz_result.get("is_score_reliable", False):
        scores.append(daraz_result["quality_score"])
    if rokomari_result.get("is_score_reliable", False):
        scores.append(rokomari_result["quality_score"])

    combined_quality = sum(scores) / len(scores) if scores else 50.0

    # Take worst-case RTO risk across sources
    _priority = {"high": 2, "medium": 1, "low": 0}
    d_rto = daraz_result.get("rto_risk", "low")
    r_rto = rokomari_result.get("rto_risk", "low")
    combined_rto = max((d_rto, r_rto), key=lambda x: _priority.get(x, 0))

    return round(combined_quality, 1), combined_rto