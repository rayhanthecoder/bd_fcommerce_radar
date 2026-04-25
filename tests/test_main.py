"""
Tests — BD-FCommerce Intelligence Radar
=========================================
Run with:   python -m pytest tests/ -v

Covers:
  - ScoringEngine: weight validation, formula correctness, counterfeit flag
  - NLPClassifier: rule-based fallback, intent counter, context manager
  - LandingPageExtractor: price parsing helpers
  - AdIntelligenceProcessor: tier lookup, longevity consistency
"""

import asyncio
import math
import pytest
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ai.scoring_engine      import ScoringEngine
from ai.nlp_classifier      import (
    _rule_based_classify,
    get_intent_summary,
    NLPClassifier,
)
from processors.ad_intelligence import AdIntelligenceProcessor, LONGEVITY_TIERS
from processors.landing_page    import _valid_price, _try_regex, _parse_schema_item


# ── ScoringEngine ─────────────────────────────────────────

class TestScoringEngine:

    def setup_method(self):
        self.scorer = ScoringEngine()

    def test_weights_sum_to_one(self):
        total = sum(ScoringEngine.WEIGHTS.values())
        assert abs(total - 1.0) < 1e-9

    def test_launch_worthy_product(self):
        result = self.scorer.calculate(
            days_active=45,
            purchase_pct=50.0,
            curiosity_pct=20.0,
            negative_pct=5.0,
            landing_price=800,
            daraz_avg_price=1400,
            bikroy_listings=80,
            review_quality_score=78.0,
            rto_risk="low",
        )
        assert result["category"] == "launch_worthy"
        assert result["validation_score"] >= 62

    def test_high_rto_forces_risky(self):
        result = self.scorer.calculate(
            days_active=60,
            purchase_pct=55.0,
            negative_pct=3.0,
            review_quality_score=70.0,
            rto_risk="high",
        )
        assert result["category"] == "risky"

    def test_saturated_market(self):
        result = self.scorer.calculate(
            days_active=30,
            purchase_pct=40.0,
            bikroy_listings=500,
        )
        assert result["category"] == "saturated"

    def test_counterfeit_flag(self):
        result = self.scorer.calculate(
            days_active=20,
            purchase_pct=30.0,
            landing_price=200,
            daraz_avg_price=1000,   # landing is 20% of Daraz → suspicious
        )
        assert result["possible_counterfeit"] is True
        assert result["category"] == "risky"
        assert result["price_score"] == 20.0

    def test_no_counterfeit_at_legitimate_margin(self):
        result = self.scorer.calculate(
            days_active=20,
            purchase_pct=30.0,
            landing_price=600,
            daraz_avg_price=1000,   # 40% cheaper — legitimate
        )
        assert result["possible_counterfeit"] is False

    def test_score_bounds(self):
        result = self.scorer.calculate(
            days_active=0,
            purchase_pct=0.0,
            negative_pct=100.0,
            review_quality_score=0.0,
            rto_risk="high",
        )
        assert 0.0 <= result["validation_score"] <= 100.0

    def test_longevity_log_scale(self):
        """30 days should give ~100 on log scale (log10(31)/log10(31)*100)."""
        result = self.scorer.calculate(days_active=30, purchase_pct=0)
        assert abs(result["ad_longevity_score"] - 100.0) < 1.0


# ── NLPClassifier ─────────────────────────────────────────

class TestRuleBasedClassify:

    def test_purchase_keywords(self):
        for text in ["দাম কত?", "order dibo", "delivery charge?"]:
            r = _rule_based_classify(text)
            assert r["intent"] == "purchase", f"Failed for: {text}"

    def test_negative_keywords(self):
        for text in ["fake product", "scam করেছে", "ভুয়া জিনিস"]:
            r = _rule_based_classify(text)
            assert r["intent"] == "negative", f"Failed for: {text}"

    def test_spam_keywords(self):
        r = _rule_based_classify("Earn 500 daily, join now!")
        assert r["intent"] == "spam"

    def test_empty_text_is_spam(self):
        assert _rule_based_classify("").get("intent") == "spam"
        assert _rule_based_classify("  ").get("intent") == "spam"

    def test_confidence_range(self):
        for text in ["দাম?", "fake", "join group", "সুন্দর"]:
            r = _rule_based_classify(text)
            assert 0.0 <= r["confidence"] <= 1.0


class TestGetIntentSummary:

    def test_empty_list(self):
        result = get_intent_summary([])
        assert result["total_comments"] == 0
        assert result["purchase_pct"] == 0.0

    def test_correct_percentages(self):
        classified = [
            {"intent": "purchase"},
            {"intent": "purchase"},
            {"intent": "negative"},
            {"intent": "spam"},
        ]
        result = get_intent_summary(classified)
        assert result["purchase_pct"]  == 50.0
        assert result["negative_pct"]  == 25.0
        assert result["spam_pct"]      == 25.0
        assert result["total_comments"] == 4

    def test_unknown_intent_goes_to_spam(self):
        classified = [{"intent": "unknown_garbage"}]
        result = get_intent_summary(classified)
        assert result["spam_pct"] == 100.0


# ── AdIntelligenceProcessor ───────────────────────────────

class TestAdIntelligence:

    def setup_method(self):
        self.proc = AdIntelligenceProcessor()

    def test_all_tiers_covered(self):
        """Every day in the normal range should map to a tier."""
        for days in [0, 1, 7, 14, 30, 60, 180, 365, 999, 2000]:
            tier_data = self.proc.get_longevity_tier(days)
            assert "tier" in tier_data
            assert tier_data["longevity_score"] >= 0

    def test_dominant_tier_for_old_ads(self):
        assert self.proc.get_longevity_tier(500)["tier"] == "dominant"

    def test_new_tier_for_fresh_ads(self):
        assert self.proc.get_longevity_tier(3)["tier"] == "new"

    def test_longevity_tiers_are_contiguous(self):
        """Gap or overlap between tiers would cause missed classifications."""
        for i in range(len(LONGEVITY_TIERS) - 1):
            _, max_d, *_ = LONGEVITY_TIERS[i]
            min_next, *_ = LONGEVITY_TIERS[i + 1]
            assert max_d == min_next, (
                f"Gap between tier {i} and {i + 1}: {max_d} != {min_next}"
            )

    def test_process_ads_empty(self):
        result = self.proc.process_ads([])
        assert result["total_ads"] == 0

    def test_longevity_matches_scoring_engine(self):
        """process_ads() log-scale must match ScoringEngine for same days_active."""
        days   = 45
        scorer = ScoringEngine()
        ads    = [{"days_active": days, "ad_text": ""}]
        proc_result  = self.proc.process_ads(ads)
        score_result = scorer.calculate(days_active=days, purchase_pct=0)
        assert abs(proc_result["longevity_score"] - score_result["ad_longevity_score"]) < 0.1


# ── LandingPageExtractor helpers ──────────────────────────

class TestLandingPageHelpers:

    def test_valid_price_bounds(self):
        assert _valid_price(100)    is True
        assert _valid_price(9)      is False   # below min
        assert _valid_price(250_000) is False  # above max

    def test_regex_finds_bangla_currency(self):
        html = "মূল্য: ৳1,250 এবং ৳950"
        result = _try_regex(html)
        assert result is not None
        assert result["price_bdt"] in (1250.0, 950.0)

    def test_regex_finds_tk_price(self):
        html = "Price: Tk. 850"
        result = _try_regex(html)
        assert result is not None
        assert result["price_bdt"] == 850.0

    def test_schema_item_in_stock(self):
        item = {
            "@type": "Product",
            "offers": {
                "price": "1200",
                "availability": "http://schema.org/InStock",
            }
        }
        result = _parse_schema_item(item)
        assert result is not None
        assert result["price_bdt"] == 1200.0
        assert result["stock_status"] == "in_stock"

    def test_schema_item_out_of_stock(self):
        item = {
            "@type": "Product",
            "offers": {"price": "500", "availability": "OutOfStock"}
        }
        result = _parse_schema_item(item)
        assert result["stock_status"] == "out_of_stock"

    def test_schema_item_invalid_type(self):
        item = {"@type": "Organization", "price": "100"}
        assert _parse_schema_item(item) is None