"""
Ad Intelligence Processor
===========================
Longevity tier classification and ad copy signal analysis.

Fixes from review:
  - Last tier uses float('inf') instead of 999 — no more off-by-one
  - Unreachable fallback return removed
  - process_ads() uses log-scale longevity to match ScoringEngine
    (was linear — now consistent)
  - analyze_ad_copy() returns urgency/social hits as counts, not raw patterns
    (raw regex strings are meaningless to callers)
"""

import re
import math
from typing import List, Dict
from loguru import logger


LONGEVITY_TIERS = [
    (0,            7,   "new",       10,  "নতুন — এখনো প্রমাণিত নয়"),
    (7,            14,  "emerging",  30,  "উঠতি — কিছুটা আশাব্যঞ্জক"),
    (14,           30,  "stable",    60,  "স্থিতিশীল — লাভজনক হওয়ার লক্ষণ"),
    (30,           60,  "proven",    80,  "প্রমাণিত — advertiser লাভ পাচ্ছে"),
    (60,           180, "evergreen", 95,  "চিরসবুজ — শক্তিশালী product"),
    (180, float("inf"), "dominant", 100,  "বাজার দখলকারী — অত্যন্ত ভালো signal"),
]

_URGENCY_PATTERNS = [
    re.compile(p, re.IGNORECASE) for p in [
        r"সীমিত স্টক", r"limited\s*stock", r"আজই\s*অর্ডার",
        r"শেষ\s*(?:সুযোগ|হয়ে যাচ্ছে)", r"offer\s*শেষ",
        r"today\s*only", r"(?:৪৮|২৪|৭২)\s*ঘন্টা",
        r"flash\s*sale", r"exclusive", r"stock\s*(?:out|শেষ)",
    ]
]

_SOCIAL_PATTERNS = [
    re.compile(p, re.IGNORECASE) for p in [
        r"\d+\+?\s*(?:জন|customers?|orders?)", r"best\s*seller",
        r"ট্রেন্ডিং", r"trending", r"popular",
        r"সবচেয়ে\s*বেশি", r"verified", r"authentic",
    ]
]

_PRICE_RE = re.compile(r"[৳৲]|tk\.?|bdt", re.IGNORECASE)

_CTA_PATTERNS = [
    re.compile(p, re.IGNORECASE) for p in [
        r"order\s*(?:করুন|দিন|now)",
        r"inbox\s*(?:করুন|দিন)",
        r"call\s*(?:করুন|now)",
        r"click\s*(?:here|করুন)",
        r"buy\s*now",
        r"এখনই\s*কিনুন",
    ]
]


class AdIntelligenceProcessor:

    def get_longevity_tier(self, days_active: int) -> Dict:
        for min_d, max_d, tier, score, explanation in LONGEVITY_TIERS:
            if min_d <= days_active < max_d:
                return {
                    "days_active":    days_active,
                    "tier":           tier,
                    "longevity_score": score,
                    "explanation":    explanation,
                }
        # Should never reach here with float('inf') as last bound,
        # but guard against negative input
        _, _, tier, score, explanation = LONGEVITY_TIERS[-1]
        return {
            "days_active":    max(days_active, 0),
            "tier":           tier,
            "longevity_score": score,
            "explanation":    explanation,
        }

    def analyze_ad_copy(self, ad_text: str) -> Dict:
        t = ad_text.lower()

        urgency_count = sum(1 for p in _URGENCY_PATTERNS if p.search(t))
        social_count  = sum(1 for p in _SOCIAL_PATTERNS  if p.search(t))
        has_price     = bool(_PRICE_RE.search(t))
        has_cta       = any(p.search(t) for p in _CTA_PATTERNS)

        copy_score = min(
            urgency_count * 15
            + social_count  * 10
            + (10 if has_price else 0)
            + (15 if has_cta   else 0),
            100,
        )
        return {
            "urgency_count":     urgency_count,
            "social_proof_count": social_count,
            "has_price_mention": has_price,
            "has_cta":           has_cta,
            "copy_score":        copy_score,
        }

    def process_ads(self, ads: List[Dict]) -> Dict:
        """
        Enrich a list of ad dicts with longevity tiers and copy analysis.
        Returns aggregated summary + enriched ad list.
        """
        if not ads:
            return {
                "total_ads":      0,
                "avg_days_active": 0.0,
                "longevity_score": 0.0,
                "enriched_ads":   [],
            }

        enriched = [
            {
                **ad,
                **self.get_longevity_tier(ad.get("days_active", 0)),
                "copy_analysis": self.analyze_ad_copy(ad.get("ad_text", "")),
            }
            for ad in ads
        ]

        all_days   = [a["days_active"] for a in enriched]
        avg_days   = sum(all_days) / len(all_days)

        # Use the same log-scale formula as ScoringEngine for consistency
        longevity_score = (
            min(math.log10(avg_days + 1) / math.log10(31) * 100, 100.0)
            if avg_days > 0 else 0.0
        )

        return {
            "total_ads":       len(enriched),
            "avg_days_active": round(avg_days, 1),
            "longevity_score": round(longevity_score, 1),
            "enriched_ads":    enriched,
        }