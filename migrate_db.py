"""
BD-FCommerce Radar — Database Migration
=========================================
Single source of truth for all schema migrations.
Called by main.py on every run (idempotent — safe to call repeatedly).

Usage:
    python migrate_db.py          # run manually
    # or automatically via main.py
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from database.models import init_db, get_engine
from sqlalchemy import text
from loguru import logger


_MIGRATIONS: list[tuple[str, str]] = [
    (
        "scores.rto_risk column",
        "ALTER TABLE scores ADD COLUMN IF NOT EXISTS rto_risk VARCHAR(20)",
    ),
    (
        "scores.review_quality_score column",
        "ALTER TABLE scores ADD COLUMN IF NOT EXISTS review_quality_score NUMERIC(5,2)",
    ),
    (
        "scores unique constraint",
        "ALTER TABLE scores DROP CONSTRAINT IF EXISTS uq_scores_product; "
        "ALTER TABLE scores ADD CONSTRAINT uq_scores_product UNIQUE (product_id)",
    ),
    (
        "market_data.rokomari_avg_price column",
        "ALTER TABLE market_data ADD COLUMN IF NOT EXISTS rokomari_avg_price NUMERIC(10,2)",
    ),
    (
        "market_data.rokomari_rating column",
        "ALTER TABLE market_data ADD COLUMN IF NOT EXISTS rokomari_rating NUMERIC(3,2)",
    ),
    (
        "youtube_ads table",
        """
        CREATE TABLE IF NOT EXISTS youtube_ads (
            id              SERIAL PRIMARY KEY,
            product_id      INTEGER REFERENCES products(id) ON DELETE CASCADE,
            ad_id           VARCHAR(255) UNIQUE NOT NULL,
            advertiser      TEXT,
            ad_format       VARCHAR(50),
            video_url       TEXT,
            thumbnail_url   TEXT,
            landing_url     TEXT,
            cta_text        TEXT,
            start_date      DATE,
            end_date        DATE,
            days_active     INTEGER DEFAULT 0,
            scraped_at      TIMESTAMPTZ DEFAULT NOW()
        )
        """,
    ),
    (
        "review_analysis table",
        """
        CREATE TABLE IF NOT EXISTS review_analysis (
            id                   SERIAL PRIMARY KEY,
            product_id           INTEGER REFERENCES products(id) ON DELETE CASCADE,
            source               VARCHAR(50) NOT NULL,
            total_reviews        INTEGER DEFAULT 0,
            quality_score        NUMERIC(5, 2),
            rto_risk             VARCHAR(20),
            alert_message        TEXT,
            positive_pct         NUMERIC(5, 2),
            negative_pct         NUMERIC(5, 2),
            quality_issues       JSONB,
            analyzed_at          TIMESTAMPTZ DEFAULT NOW()
        )
        """,
    ),
    (
        "review_analysis unique constraint",
        "ALTER TABLE review_analysis DROP CONSTRAINT IF EXISTS uq_review_product_source; "
        "ALTER TABLE review_analysis ADD CONSTRAINT uq_review_product_source UNIQUE (product_id, source)",
    ),
    (
        "idx_youtube_product_id",
        "CREATE INDEX IF NOT EXISTS idx_youtube_product_id ON youtube_ads(product_id)",
    ),
    (
        "youtube_ads.ad_format column",
        "ALTER TABLE youtube_ads ADD COLUMN IF NOT EXISTS ad_format VARCHAR(50)",
    ),
    (
        "idx_youtube_format",
        "CREATE INDEX IF NOT EXISTS idx_youtube_format ON youtube_ads(ad_format)",
    ),
    (
        "idx_review_product_id",
        "CREATE INDEX IF NOT EXISTS idx_review_product_id ON review_analysis(product_id)",
    ),
    (
        "idx_review_rto",
        "CREATE INDEX IF NOT EXISTS idx_review_rto ON review_analysis(rto_risk)",
    ),
    (
        "idx_scores_category",
        "CREATE INDEX IF NOT EXISTS idx_scores_category ON scores(category)",
    ),
    (
        "idx_scores_score_desc",
        "CREATE INDEX IF NOT EXISTS idx_scores_score_desc ON scores(validation_score DESC)",
    ),
]


def migrate() -> None:
    """Run all pending migrations. Idempotent — safe to call on every startup."""
    logger.info("=== Running DB migrations ===")
    engine = get_engine()

    success = 0
    skipped = 0

    with engine.connect() as conn:
        for name, sql in _MIGRATIONS:
            # Each statement runs in its own savepoint so one failure
            # doesn't abort the whole transaction
            for statement in [s.strip() for s in sql.split(";") if s.strip()]:
                try:
                    conn.execute(text(statement))
                    conn.commit()
                    success += 1
                    logger.debug(f"  ✅ {name}")
                except Exception as exc:
                    conn.rollback()
                    skipped += 1
                    logger.debug(f"  — {name}: {exc}")

    logger.info(f"=== Migrations done: {success} applied, {skipped} skipped ===")


if __name__ == "__main__":
    init_db()
    migrate()
    print("\n✅ Database migration complete. You can now run:")
    print("   streamlit run dashboard/app.py\n")