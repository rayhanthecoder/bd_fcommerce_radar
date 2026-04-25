"""
Banglish NLP Intent Classifier
================================
Facebook comment intent classification.
4 categories: purchase | curiosity | negative | spam

Fixes from review:
  - httpx client managed via async context manager (no leak)
  - get_intent_summary() is now a module-level function (not a method)
    so callers don't instantiate a class just to call a stateless helper
  - Intent counter bug fixed (was silently dropping unknown intents)
  - classify() raises early if client not initialized
  - Batch fallback is per-item, not per-batch
"""

import re
import json
import httpx
from typing import Dict, List, Optional
from loguru import logger
from config import OLLAMA_HOST, OLLAMA_MODEL

SYSTEM_PROMPT = """\
তুমি একজন বাংলাদেশি ই-কমার্স বিশেষজ্ঞ। Facebook কমেন্ট analyze করো।

প্রতিটি কমেন্টের intent:
- purchase : দাম জিজ্ঞাসা, order, delivery, inbox
- curiosity: সাধারণ আগ্রহ, প্রশংসা
- negative : অভিযোগ, scam রিভিউ, খারাপ মন্তব্য
- spam     : অপ্রাসঙ্গিক, বিজ্ঞাপন, emoji-only

উদাহরণ:
"দাম কত? order dibo" → {"intent":"purchase","confidence":0.96}
"delivery charge কত?" → {"intent":"purchase","confidence":0.93}
"khub sundor design"  → {"intent":"curiosity","confidence":0.87}
"fake product. scammer" → {"intent":"negative","confidence":0.98}
"Earn 5000 taka daily!" → {"intent":"spam","confidence":0.99}

শুধু JSON, অন্য কথা নয়।
"""

BATCH_SYSTEM_PROMPT = """\
তুমি একজন বাংলাদেশি ই-কমার্স বিশেষজ্ঞ। একাধিক Facebook কমেন্ট classify করো।
intent: purchase | curiosity | negative | spam

JSON array হিসেবে উত্তর দাও (কমেন্ট-সংখ্যার সমান objects):
[{"intent":"purchase","confidence":0.93}, ...]
শুধু JSON array, অন্য কথা নয়।
"""

_VALID_INTENTS = frozenset({"purchase", "curiosity", "negative", "spam"})

_PURCHASE_KW = re.compile(
    r"দাম|price|কত|order|অর্ডার|inbox|delivery|পাঠান|নেব|কিনব|charge|courier|cod",
    re.IGNORECASE,
)
_NEGATIVE_KW = re.compile(
    r"fake|scam|প্রতারণা|পালাই|ভুয়া|নকল|খারাপ|বাজে|ফেরত|টাকা নিয়ে|বিশ্বাস নেই",
    re.IGNORECASE,
)
_SPAM_KW = re.compile(
    r"earn|join|group|click here|bit\.ly|tinyurl|follow|subscribe",
    re.IGNORECASE,
)


# ── Module-level helper (no class needed) ─────────────────

def _rule_based_classify(text: str) -> Dict:
    t = text.strip()
    if not t or len(t) < 3:
        return {"intent": "spam", "confidence": 0.70}
    if _NEGATIVE_KW.search(t):
        return {"intent": "negative",  "confidence": 0.75}
    if _PURCHASE_KW.search(t):
        return {"intent": "purchase",  "confidence": 0.72}
    if _SPAM_KW.search(t):
        return {"intent": "spam",      "confidence": 0.78}
    return {"intent": "curiosity",     "confidence": 0.60}


def _parse_intent(raw: dict) -> tuple[str, float]:
    """Validate and normalise a single intent result dict."""
    intent     = raw.get("intent", "spam")
    confidence = max(0.0, min(1.0, float(raw.get("confidence", 0.5))))
    if intent not in _VALID_INTENTS:
        intent = "spam"
    return intent, confidence


def get_intent_summary(classified: List[Dict]) -> Dict:
    """
    Aggregate a list of classified comment dicts into percentage breakdown.
    Module-level function — no class instantiation required.
    """
    total = len(classified)
    if total == 0:
        return {
            "total_comments": 0,
            "purchase_pct": 0.0,
            "curiosity_pct": 0.0,
            "negative_pct": 0.0,
            "spam_pct": 0.0,
            "raw_counts": {"purchase": 0, "curiosity": 0, "negative": 0, "spam": 0},
        }

    counts = {"purchase": 0, "curiosity": 0, "negative": 0, "spam": 0}
    for item in classified:
        intent = item.get("intent", "spam")
        if intent in counts:
            counts[intent] += 1
        else:
            counts["spam"] += 1     # unknown intent → spam bucket

    return {
        "total_comments": total,
        "purchase_pct":  round(counts["purchase"]  / total * 100, 1),
        "curiosity_pct": round(counts["curiosity"] / total * 100, 1),
        "negative_pct":  round(counts["negative"]  / total * 100, 1),
        "spam_pct":      round(counts["spam"]       / total * 100, 1),
        "raw_counts":    counts,
    }


# ── Classifier class ──────────────────────────────────────

class NLPClassifier:
    """
    Must be used as an async context manager so the httpx client
    is created and closed correctly:

        async with NLPClassifier() as clf:
            result = await clf.classify("দাম কত?")
    """

    BATCH_SIZE = 5

    def __init__(self):
        self._api_url   = f"{OLLAMA_HOST}/api/chat"
        self._client: Optional[httpx.AsyncClient] = None
        self._ollama_ok = True

    async def __aenter__(self):
        self._client = httpx.AsyncClient(timeout=60)
        return self

    async def __aexit__(self, *_):
        if self._client:
            await self._client.aclose()
            self._client = None

    # ── Single classify ───────────────────────────────────

    async def classify(self, comment: str) -> Dict:
        if not self._ollama_ok:
            return _rule_based_classify(comment)
        if self._client is None:
            raise RuntimeError(
                "NLPClassifier must be used as an async context manager."
            )

        payload = {
            "model":    OLLAMA_MODEL,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user",   "content": f"কমেন্ট: {comment}"},
            ],
            "stream": False,
            "format": "json",
        }
        try:
            r = await self._client.post(self._api_url, json=payload)
            r.raise_for_status()
            raw    = json.loads(r.json()["message"]["content"])
            intent, confidence = _parse_intent(raw)
            return {"intent": intent, "confidence": confidence}
        except (httpx.ConnectError, httpx.TimeoutException) as exc:
            logger.warning(f"Ollama unreachable: {exc} — switching to rule-based")
            self._ollama_ok = False
            return _rule_based_classify(comment)
        except Exception as exc:
            logger.error(f"classify() error: {exc}")
            return _rule_based_classify(comment)

    # ── Batch classify ────────────────────────────────────

    async def classify_batch(self, comments: List[str]) -> List[Dict]:
        """
        Returns a list of dicts: [{"comment": str, "intent": str, "confidence": float}, ...]
        Falls back per-item to rule-based when Ollama fails.
        """
        if not comments:
            return []

        results: List[Dict] = []

        for i in range(0, len(comments), self.BATCH_SIZE):
            batch = comments[i: i + self.BATCH_SIZE]
            batch_results = await self._classify_batch_chunk(batch)
            results.extend(batch_results)

        return results

    async def _classify_batch_chunk(self, batch: List[str]) -> List[Dict]:
        """Classify one chunk; falls back per-item on any failure."""
        if not self._ollama_ok or self._client is None:
            return [{"comment": c, **_rule_based_classify(c)} for c in batch]

        numbered = "\n".join(f"{j + 1}. {c}" for j, c in enumerate(batch))
        payload  = {
            "model":    OLLAMA_MODEL,
            "messages": [
                {"role": "system", "content": BATCH_SYSTEM_PROMPT},
                {"role": "user",   "content": numbered},
            ],
            "stream": False,
            "format": "json",
        }

        raw_list: List[Dict] = []
        try:
            r = await self._client.post(self._api_url, json=payload)
            r.raise_for_status()
            parsed = json.loads(r.json()["message"]["content"])
            if isinstance(parsed, list):
                raw_list = parsed
            elif isinstance(parsed, dict) and "results" in parsed:
                raw_list = parsed["results"]
        except (httpx.ConnectError, httpx.TimeoutException) as exc:
            logger.warning(f"Ollama batch unreachable: {exc} — rule-based fallback")
            self._ollama_ok = False
        except Exception as exc:
            logger.error(f"classify_batch chunk error: {exc}")

        out: List[Dict] = []
        for j, comment in enumerate(batch):
            if j < len(raw_list) and isinstance(raw_list[j], dict):
                try:
                    intent, confidence = _parse_intent(raw_list[j])
                except (TypeError, ValueError):
                    intent, confidence = _rule_based_classify(comment)["intent"], _rule_based_classify(comment)["confidence"]
            else:
                fb                 = _rule_based_classify(comment)
                intent, confidence = fb["intent"], fb["confidence"]
            out.append({"comment": comment, "intent": intent, "confidence": confidence})

        return out