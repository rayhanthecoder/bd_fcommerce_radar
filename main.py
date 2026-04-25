"""
BD-FCommerce Intelligence Radar — Main Pipeline
=================================================
Usage:
  python main.py --keyword "পাঞ্জাবি" --limit 20
  python main.py --keyword "গ্যাজেট"  --limit 10 --force
  python main.py --keyword "বই"       --limit 15 --youtube

Fixes from review:
  - _ensure_columns() removed — delegates to migrate_db.migrate()
  - NLPClassifier and MarketplaceReviewAnalyzer used as async context managers
    (no resource leaks)
  - get_intent_summary() called as a module function, not via throwaway instance
  - Score upserted (INSERT … ON CONFLICT DO UPDATE) to handle --force cleanly
  - combine_review_scores() from review_analyzer used for Rokomari relevance
    guard (sparse reviews excluded from average)
  - Warning logged when no marketplace reviews found
  - All DB writes in a single atomic transaction
"""

import asyncio
import argparse
from datetime import date, timezone, datetime
from loguru import logger
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from config import DEFAULT_FB_LIMIT, DEFAULT_YT_LIMIT, MAX_COMMENTS
from database.models import (
    init_db, get_db, get_engine,
    Product, Ad, YouTubeAd, LandingPage, MarketData,
    Comment, ReviewAnalysis, Score,
)
from scrapers.facebook_ads   import FacebookAdScraper
from scrapers.youtube_ads    import YouTubeAdScraper
from scrapers.comment_scraper import CommentScraper
from processors.landing_page  import LandingPageExtractor
from processors.market_validator import MarketValidator
from ai.nlp_classifier   import NLPClassifier, get_intent_summary
from ai.review_analyzer  import MarketplaceReviewAnalyzer, combine_review_scores
from ai.scoring_engine   import ScoringEngine
import migrate_db

import os
os.makedirs("logs", exist_ok=True)

logger.add(
    "logs/pipeline_{time:YYYY-MM-DD}.log",
    rotation="1 day",
    retention="30 days",
    level="INFO",
    encoding="utf-8",
)


# ── Duplicate run guard ────────────────────────────────────

def _keyword_run_today(keyword: str) -> bool:
    engine = get_engine()
    today  = date.today().isoformat()
    with engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT 1 FROM products "
                "WHERE keyword = :kw AND created_at::date = :today LIMIT 1"
            ),
            {"kw": keyword, "today": today},
        ).fetchone()
    return row is not None


# ── Parallel landing page extraction ──────────────────────

async def _extract_landing_pages(
    ads_data:   list,
    extractor:  LandingPageExtractor,
    concurrency: int = 5,
) -> dict:
    semaphore = asyncio.Semaphore(concurrency)
    results:  dict = {}

    async def _one(ad: dict):
        if not ad.get("landing_url"):
            results[ad["ad_id"]] = None
            return
        async with semaphore:
            lp = await extractor.extract(ad["landing_url"])
            results[ad["ad_id"]] = lp

    await asyncio.gather(*[_one(ad) for ad in ads_data])
    return results


# ── Main pipeline ──────────────────────────────────────────

async def run_pipeline(
    keyword:     str,
    limit:       int  = DEFAULT_FB_LIMIT,
    force:       bool = False,
    run_youtube: bool = False,
) -> None:
    logger.info(f"=== Pipeline started: '{keyword}' (limit={limit}, youtube={run_youtube}) ===")

    # Ensure all DB tables and columns exist
    migrate_db.migrate()

    if not force and _keyword_run_today(keyword):
        logger.warning(f"'{keyword}' already analyzed today. Use --force to re-run.")
        return

    extractor  = LandingPageExtractor()
    scorer     = ScoringEngine()

    # ── Step 1: Facebook Ads ──────────────────────────────
    logger.info("Step 1: Facebook Ad scraping…")
    fb_scraper = FacebookAdScraper(keyword=keyword, limit=limit)
    ads_data   = await fb_scraper.scrape()

    if not ads_data:
        logger.warning(
            f"No Facebook ads found for '{keyword}'. "
            "Continuing with market/review data only."
        )

    logger.info(f"Facebook: {len(ads_data)} ads")

    # ── Step 2: YouTube Ads (optional) ───────────────────
    yt_ads_data: list = []
    if run_youtube:
        logger.info("Step 2: YouTube Ad scraping…")
        yt_scraper  = YouTubeAdScraper(keyword=keyword, limit=DEFAULT_YT_LIMIT)
        yt_ads_data = await yt_scraper.scrape()
        logger.info(f"YouTube: {len(yt_ads_data)} ads")

    # ── Step 3: Parallel data collection ─────────────────
    logger.info("Step 3: Parallel landing pages + market + comments…")

    comment_scraper = CommentScraper(max_comments_per_post=MAX_COMMENTS)
    validator       = MarketValidator()

    if ads_data:
        lp_task      = asyncio.create_task(
            _extract_landing_pages(ads_data, extractor, concurrency=5)
        )
        comment_task = asyncio.create_task(
            comment_scraper.scrape_ads(ads_data, concurrency=2)
        )
        market_task  = asyncio.create_task(validator.validate(keyword))
        lp_map, comment_map, market_data = await asyncio.gather(
            lp_task, comment_task, market_task
        )
    else:
        lp_map      = {}
        comment_map = {}
        market_data = await validator.validate(keyword)

    # ── Step 4: Facebook Comment NLP ─────────────────────
    logger.info("Step 4: NLP intent classification…")
    all_classified: dict = {}

    if ads_data:
        async with NLPClassifier() as clf:
            for ad in ads_data:
                ad_id    = ad["ad_id"]
                comments = comment_map.get(ad_id, [])
                if comments:
                    all_classified[ad_id] = await clf.classify_batch(comments)
                else:
                    all_classified[ad_id] = []

    all_items      = [item for items in all_classified.values() for item in items]
    intent_summary = get_intent_summary(all_items) if all_items else {
        "purchase_pct": 0.0,
        "curiosity_pct": 0.0,
        "negative_pct":  0.0,
    }

    # ── Step 5: Marketplace Review Analysis ───────────────
    logger.info("Step 5: Marketplace review analysis…")

    daraz_reviews    = market_data.get("daraz_reviews",    [])
    rokomari_reviews = market_data.get("rokomari_reviews", [])

    if not daraz_reviews and not rokomari_reviews:
        logger.warning(
            "No marketplace reviews found for this keyword. "
            "review_quality_score will use the neutral default (50.0)."
        )

    async with MarketplaceReviewAnalyzer() as review_analyzer:
        daraz_result    = await review_analyzer.analyze(daraz_reviews,    source="daraz")
        rokomari_result = await review_analyzer.analyze(rokomari_reviews, source="rokomari")

    review_quality_score, combined_rto = combine_review_scores(
        daraz_result, rokomari_result
    )

    # ── Step 6: Scoring ───────────────────────────────────
    logger.info("Step 6: Calculating validation score…")

    landing_prices  = [
        lp["price_bdt"]
        for lp in lp_map.values()
        if lp and lp.get("price_bdt")
    ]
    avg_days_active   = (
        sum(a["days_active"] for a in ads_data) / len(ads_data)
        if ads_data else 0
    )
    avg_landing_price = (
        sum(landing_prices) / len(landing_prices)
        if landing_prices else None
    )

    score_data = scorer.calculate(
        days_active          = int(avg_days_active),
        purchase_pct         = intent_summary.get("purchase_pct",  0.0),
        curiosity_pct        = intent_summary.get("curiosity_pct", 0.0),
        negative_pct         = intent_summary.get("negative_pct",  0.0),
        landing_price        = avg_landing_price,
        daraz_avg_price      = market_data.get("daraz_avg_price"),
        bikroy_listings      = market_data.get("bikroy_listings", 0),
        review_quality_score = review_quality_score,
        rto_risk             = combined_rto,
    )

    # ── Step 7: Atomic DB write ───────────────────────────
    logger.info("Step 7: Atomic database write…")

    with get_db() as db:
        product = Product(
            keyword  = keyword,
            platform = "facebook+youtube" if run_youtube else "facebook",
        )
        db.add(product)
        db.flush()      # get product.id without committing

        # Facebook ads
        ad_objs: dict = {}
        for ad_raw in ads_data:
            ad_obj = Ad(
                product_id  = product.id,
                ad_id       = ad_raw["ad_id"],
                advertiser  = ad_raw["advertiser"],
                start_date  = ad_raw["start_date"],
                days_active = ad_raw["days_active"],
                ad_text     = ad_raw["ad_text"],
                landing_url = ad_raw["landing_url"],
            )
            db.add(ad_obj)
            ad_objs[ad_raw["ad_id"]] = ad_obj
        db.flush()

        # YouTube ads
        for yt in yt_ads_data:
            db.add(YouTubeAd(
                product_id    = product.id,
                ad_id         = yt["ad_id"],
                advertiser    = yt["advertiser"],
                ad_format     = yt["ad_format"],
                video_url     = yt["video_url"],
                thumbnail_url = yt["thumbnail_url"],
                landing_url   = yt["landing_url"],
                cta_text      = yt["cta_text"],
                start_date    = yt["start_date"],
                end_date      = yt["end_date"],
                days_active   = yt["days_active"],
            ))

        # Landing pages
        for ad_id, lp_data in lp_map.items():
            if not lp_data:
                continue
            ad_obj = ad_objs.get(ad_id)
            if not ad_obj:
                continue
            db.add(LandingPage(
                ad_id         = ad_obj.id,
                url           = lp_data.get("url"),
                price_bdt     = lp_data.get("price_bdt"),
                stock_status  = lp_data.get("stock_status"),
                platform_type = lp_data.get("platform_type"),
            ))

        # Market data
        db.add(MarketData(
            product_id         = product.id,
            daraz_avg_price    = market_data.get("daraz_avg_price"),
            daraz_rating       = market_data.get("daraz_rating"),
            rokomari_avg_price = market_data.get("rokomari_avg_price"),
            rokomari_rating    = market_data.get("rokomari_rating"),
            bikroy_listings    = market_data.get("bikroy_listings", 0),
        ))

        # Comments
        for ad_id, classified_list in all_classified.items():
            ad_obj = ad_objs.get(ad_id)
            if not ad_obj:
                continue
            for item in classified_list:
                db.add(Comment(
                    ad_id        = ad_obj.id,
                    comment_text = item["comment"],
                    intent       = item["intent"],
                    confidence   = item["confidence"],
                ))

        # Review analysis — upsert by (product_id, source)
        for review_result in (daraz_result, rokomari_result):
            if review_result["total_reviews"] == 0:
                continue
            stmt = (
                pg_insert(ReviewAnalysis)
                .values(
                    product_id     = product.id,
                    source         = review_result["source"],
                    total_reviews  = review_result["total_reviews"],
                    quality_score  = review_result["quality_score"],
                    rto_risk       = review_result["rto_risk"],
                    alert_message  = review_result["alert_message"],
                    positive_pct   = review_result["positive_pct"],
                    negative_pct   = review_result["negative_pct"],
                    quality_issues = review_result["quality_issues"],
                )
                .on_conflict_do_update(
                    constraint="uq_review_product_source",
                    set_={
                        "total_reviews":  review_result["total_reviews"],
                        "quality_score":  review_result["quality_score"],
                        "rto_risk":       review_result["rto_risk"],
                        "alert_message":  review_result["alert_message"],
                        "positive_pct":   review_result["positive_pct"],
                        "negative_pct":   review_result["negative_pct"],
                        "quality_issues": review_result["quality_issues"],
                        "analyzed_at":    datetime.now(timezone.utc),
                    },
                )
            )
            db.execute(stmt)

        # Score — upsert by product_id
        score_stmt = (
            pg_insert(Score)
            .values(
                product_id           = product.id,
                validation_score     = score_data["validation_score"],
                ad_longevity_score   = score_data["ad_longevity_score"],
                intent_score         = score_data["intent_score"],
                price_score          = score_data["price_score"],
                saturation_score     = score_data["saturation_score"],
                review_quality_score = score_data["review_quality_score"],
                rto_risk             = score_data["rto_risk"],
                category             = score_data["category"],
            )
            .on_conflict_do_update(
                constraint="uq_scores_product",
                set_={
                    "validation_score":     score_data["validation_score"],
                    "ad_longevity_score":   score_data["ad_longevity_score"],
                    "intent_score":         score_data["intent_score"],
                    "price_score":          score_data["price_score"],
                    "saturation_score":     score_data["saturation_score"],
                    "review_quality_score": score_data["review_quality_score"],
                    "rto_risk":             score_data["rto_risk"],
                    "category":             score_data["category"],
                    "scored_at":            datetime.now(timezone.utc),
                },
            )
        )
        db.execute(score_stmt)
        db.flush()
        product_id_saved = product.id   # save before session closes
        # get_db() auto-commits on clean exit

    logger.info(f"DB write complete. Product id={product_id_saved}")

    # ── Summary ───────────────────────────────────────────
    print("\n" + "=" * 60)
    print(scorer.explain(score_data))
    print(f"\n  Keyword          : {keyword}")
    print(f"  FB Ads analyzed  : {len(ads_data)}")
    print(f"  YT Ads analyzed  : {len(yt_ads_data)}")
    print(f"  Avg days active  : {avg_days_active:.0f}")
    print(f"  Landing prices   : {len(landing_prices)} found")
    print(f"  Comments analyzed: {len(all_items)}")
    print(f"  Purchase intent  : {intent_summary.get('purchase_pct', 0):.1f}%")
    print(f"  Negative intent  : {intent_summary.get('negative_pct', 0):.1f}%")
    print(f"  Daraz avg price  : ৳{market_data.get('daraz_avg_price', 'N/A')}")
    print(f"  Rokomari price   : ৳{market_data.get('rokomari_avg_price', 'N/A')}")
    print(f"  Bikroy listings  : {market_data.get('bikroy_listings', 0)}")
    print(f"  Review quality   : {review_quality_score:.1f}/100")
    print(f"\n  {daraz_result['alert_message']}")
    if rokomari_result["total_reviews"] > 0:
        print(f"  {rokomari_result['alert_message']}")
    print("=" * 60)
    logger.info(f"=== Pipeline complete for '{keyword}' ===")


# ── Entry point ────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="BD-FCommerce Intelligence Radar")
    parser.add_argument("--keyword", required=True, help="Search keyword (e.g. পাঞ্জাবি)")
    parser.add_argument("--limit",   type=int, default=DEFAULT_FB_LIMIT)
    parser.add_argument("--force",   action="store_true", help="Re-run even if analyzed today")
    parser.add_argument("--youtube", action="store_true", help="Also scrape YouTube ads")
    args = parser.parse_args()

    init_db()
    asyncio.run(run_pipeline(
        keyword     = args.keyword,
        limit       = args.limit,
        force       = args.force,
        run_youtube = args.youtube,
    ))