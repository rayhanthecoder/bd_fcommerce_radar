"""
Scoring Engine
===============
5-signal weighted validation score (0-100).

Fixes from review:
  - __init__ asserts weights sum to 1.0 — prevents silent wrong scores
  - Longevity uses log-scale (was duplicated with linear in AdIntelligenceProcessor)
  - Price arbitrage fraud signal: landing_price < daraz * 0.5 → suspicious flag
  - rto_risk "high" forces category = "risky" regardless of score
  - explain() includes arbitrage warning when detected
"""

import math
from typing import Dict, Optional
from loguru import logger


class ScoringEngine:

    # Weights must sum to exactly 1.0 — validated in __init__
    WEIGHTS = {
        "ad_longevity":   0.25,
        "intent":         0.25,
        "price_margin":   0.20,
        "saturation":     0.15,
        "review_quality": 0.15,
    }

    LAUNCH_MIN_SCORE    = 62
    LAUNCH_MAX_NEGATIVE = 20
    SATURATED_LISTINGS  = 400

    # If landing price is less than this fraction of Daraz avg, flag as
    # possible counterfeit sourcing (not genuine margin).
    ARBITRAGE_FRAUD_RATIO = 0.50

    def __init__(self):
        total = round(sum(self.WEIGHTS.values()), 10)
        assert abs(total - 1.0) < 1e-9, (
            f"ScoringEngine.WEIGHTS must sum to 1.0, got {total}. "
            f"Fix the weights dict before running."
        )

    def calculate(
        self,
        days_active:          int,
        purchase_pct:         float,
        curiosity_pct:        float           = 0.0,
        negative_pct:         float           = 0.0,
        landing_price:        Optional[float] = None,
        daraz_avg_price:      Optional[float] = None,
        bikroy_listings:      int             = 0,
        review_quality_score: float           = 50.0,
        rto_risk:             str             = "low",
    ) -> Dict:
        """
        Calculate validation score and product category.

        Args:
            days_active:          average days FB/YT ads have been running
            purchase_pct:         % of comments with purchase intent
            curiosity_pct:        % of comments with curiosity intent
            negative_pct:         % of comments with negative intent
            landing_price:        avg price from landing pages (BDT)
            daraz_avg_price:      avg price on Daraz (BDT) for the same keyword
            bikroy_listings:      number of listings on Bikroy (saturation proxy)
            review_quality_score: combined score from MarketplaceReviewAnalyzer (0-100)
            rto_risk:             "high" | "medium" | "low"

        Returns:
            Dict with validation_score, sub-scores, category, flags
        """

        # ── 1. Ad Longevity (log-scale) ──────────────────
        if days_active <= 0:
            longevity_score = 0.0
        else:
            longevity_score = min(
                math.log10(days_active + 1) / math.log10(31) * 100,
                100.0,
            )

        # ── 2. Intent Score ───────────────────────────────
        intent_score = max(0.0, min(100.0,
            purchase_pct  * 0.70
            + curiosity_pct * 0.20
            - negative_pct  * 0.50
        ))

        # ── 3. Price Margin Score + arbitrage fraud check ─
        price_score             = 50.0
        possible_counterfeit    = False

        if landing_price and daraz_avg_price and daraz_avg_price > 0:
            margin_pct = (daraz_avg_price - landing_price) / daraz_avg_price * 100

            if landing_price < daraz_avg_price * self.ARBITRAGE_FRAUD_RATIO:
                # Price is suspiciously low — likely replica sourcing
                possible_counterfeit = True
                price_score          = 20.0
                logger.warning(
                    f"Possible counterfeit: landing ৳{landing_price:.0f} vs "
                    f"Daraz ৳{daraz_avg_price:.0f} "
                    f"({100 - margin_pct:.0f}% cheaper)"
                )
            elif margin_pct >= 40:   price_score = 100.0
            elif margin_pct >= 25:   price_score = 85.0
            elif margin_pct >= 15:   price_score = 70.0
            elif margin_pct >= 0:    price_score = 50.0
            elif margin_pct >= -15:  price_score = 30.0
            else:                    price_score = 10.0

        # ── 4. Saturation Score (inverse) ─────────────────
        if bikroy_listings   <=  30:  saturation_score = 100.0
        elif bikroy_listings <= 100:  saturation_score =  85.0
        elif bikroy_listings <= 250:  saturation_score =  65.0
        elif bikroy_listings <= 400:  saturation_score =  40.0
        else:                         saturation_score =  15.0

        # ── 5. Review Quality Score ───────────────────────
        rto_penalty      = {"high": 25, "medium": 10, "low": 0}.get(rto_risk, 0)
        adj_review_score = max(0.0, min(100.0, review_quality_score - rto_penalty))

        # ── Weighted final score ──────────────────────────
        validation_score = round(max(0.0, min(100.0,
            longevity_score  * self.WEIGHTS["ad_longevity"]
            + intent_score   * self.WEIGHTS["intent"]
            + price_score    * self.WEIGHTS["price_margin"]
            + saturation_score * self.WEIGHTS["saturation"]
            + adj_review_score * self.WEIGHTS["review_quality"]
        )), 2)

        # ── Category ──────────────────────────────────────
        if bikroy_listings > self.SATURATED_LISTINGS:
            category = "saturated"
        elif rto_risk == "high" or possible_counterfeit:
            category = "risky"
        elif (
            validation_score >= self.LAUNCH_MIN_SCORE
            and negative_pct < self.LAUNCH_MAX_NEGATIVE
        ):
            category = "launch_worthy"
        else:
            category = "risky"

        result = {
            "validation_score":      validation_score,
            "ad_longevity_score":    round(longevity_score,    2),
            "intent_score":          round(intent_score,       2),
            "price_score":           round(price_score,        2),
            "saturation_score":      round(saturation_score,   2),
            "review_quality_score":  round(adj_review_score,   2),
            "rto_risk":              rto_risk,
            "category":              category,
            "possible_counterfeit":  possible_counterfeit,
        }
        logger.info(
            f"Score: {validation_score:.1f} → [{category.upper()}] | "
            f"RTO: {rto_risk} | Counterfeit flag: {possible_counterfeit}"
        )
        return result

    def explain(self, score_data: Dict) -> str:
        cat_icons = {
            "launch_worthy": "✅",
            "risky":         "⚠️",
            "saturated":     "🔴",
        }
        rto_icons = {"high": "🚨", "medium": "⚠️", "low": "✅"}
        cat  = score_data["category"]
        icon = cat_icons.get(cat, "")
        rto_icon = rto_icons.get(score_data.get("rto_risk", "low"), "")

        lines = [
            f"Validation Score   : {score_data['validation_score']:.1f} / 100",
            f"  Ad longevity     : {score_data['ad_longevity_score']:.1f} / 100",
            f"  Intent           : {score_data['intent_score']:.1f} / 100",
            f"  Price margin     : {score_data['price_score']:.1f} / 100",
            f"  Saturation       : {score_data['saturation_score']:.1f} / 100",
            f"  Review quality   : {score_data['review_quality_score']:.1f} / 100",
            f"  RTO Risk         : {rto_icon} {score_data.get('rto_risk', 'low').upper()}",
            f"  → Category       : {icon} {cat.upper()}",
        ]
        if score_data.get("possible_counterfeit"):
            lines.append(
                "  ⚠️  PRICE ALERT  : Landing price is <50% of Daraz avg — "
                "possible counterfeit sourcing."
            )
        return "\n".join(lines)