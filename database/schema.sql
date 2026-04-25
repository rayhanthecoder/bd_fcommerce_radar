-- ================================================================
-- BD-FCommerce Intelligence Radar — Database Schema
-- Run: psql -U postgres -d fcommerce_radar -f database/schema.sql
-- Safe to re-run (all statements use IF NOT EXISTS / IF EXISTS guards)
-- ================================================================

CREATE TABLE IF NOT EXISTS products (
    id              SERIAL PRIMARY KEY,
    keyword         VARCHAR(255) NOT NULL,
    name            TEXT,
    source_url      TEXT,
    platform        VARCHAR(50),
    created_at      TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS ads (
    id              SERIAL PRIMARY KEY,
    product_id      INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    ad_id           VARCHAR(255) UNIQUE NOT NULL,
    advertiser      TEXT,
    start_date      DATE,
    days_active     INTEGER DEFAULT 0,
    ad_text         TEXT,
    landing_url     TEXT,
    scraped_at      TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS youtube_ads (
    id              SERIAL PRIMARY KEY,
    product_id      INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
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
);

CREATE TABLE IF NOT EXISTS landing_pages (
    id              SERIAL PRIMARY KEY,
    ad_id           INTEGER NOT NULL REFERENCES ads(id) ON DELETE CASCADE,
    url             TEXT,
    price_bdt       NUMERIC(10, 2),
    stock_status    VARCHAR(50),
    platform_type   VARCHAR(50),
    scraped_at      TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS market_data (
    id                   SERIAL PRIMARY KEY,
    product_id           INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    daraz_avg_price      NUMERIC(10, 2),
    daraz_rating         NUMERIC(3, 2),
    rokomari_avg_price   NUMERIC(10, 2),
    rokomari_rating      NUMERIC(3, 2),
    bikroy_listings      INTEGER DEFAULT 0,
    scraped_at           TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS comments (
    id              SERIAL PRIMARY KEY,
    ad_id           INTEGER NOT NULL REFERENCES ads(id) ON DELETE CASCADE,
    comment_text    TEXT,
    intent          VARCHAR(50),
    confidence      NUMERIC(4, 3),
    analyzed_at     TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS review_analysis (
    id                   SERIAL PRIMARY KEY,
    product_id           INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    source               VARCHAR(50) NOT NULL,
    total_reviews        INTEGER DEFAULT 0,
    quality_score        NUMERIC(5, 2),
    rto_risk             VARCHAR(20),
    alert_message        TEXT,
    positive_pct         NUMERIC(5, 2),
    negative_pct         NUMERIC(5, 2),
    quality_issues       JSONB,
    analyzed_at          TIMESTAMPTZ DEFAULT NOW(),

    CONSTRAINT uq_review_product_source UNIQUE (product_id, source)
);

CREATE TABLE IF NOT EXISTS scores (
    id                    SERIAL PRIMARY KEY,
    product_id            INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    validation_score      NUMERIC(5, 2),
    ad_longevity_score    NUMERIC(5, 2),
    intent_score          NUMERIC(5, 2),
    price_score           NUMERIC(5, 2),
    saturation_score      NUMERIC(5, 2),
    review_quality_score  NUMERIC(5, 2),
    rto_risk              VARCHAR(20),
    category              VARCHAR(50),
    scored_at             TIMESTAMPTZ DEFAULT NOW(),

    CONSTRAINT uq_scores_product UNIQUE (product_id)
);

-- ================================================================
-- INDEXES
-- ================================================================
CREATE INDEX IF NOT EXISTS idx_products_keyword    ON products(keyword);
CREATE INDEX IF NOT EXISTS idx_products_created    ON products(created_at DESC);

CREATE INDEX IF NOT EXISTS idx_ads_product_id      ON ads(product_id);
CREATE INDEX IF NOT EXISTS idx_ads_days_active     ON ads(days_active DESC);

CREATE INDEX IF NOT EXISTS idx_youtube_product_id  ON youtube_ads(product_id);
CREATE INDEX IF NOT EXISTS idx_youtube_format      ON youtube_ads(ad_format);

CREATE INDEX IF NOT EXISTS idx_landing_ad_id       ON landing_pages(ad_id);

CREATE INDEX IF NOT EXISTS idx_market_product_id   ON market_data(product_id);

CREATE INDEX IF NOT EXISTS idx_comments_ad_id      ON comments(ad_id);
CREATE INDEX IF NOT EXISTS idx_comments_intent     ON comments(intent);

CREATE INDEX IF NOT EXISTS idx_review_product_id   ON review_analysis(product_id);
CREATE INDEX IF NOT EXISTS idx_review_rto          ON review_analysis(rto_risk);

CREATE INDEX IF NOT EXISTS idx_scores_product_id   ON scores(product_id);
CREATE INDEX IF NOT EXISTS idx_scores_category     ON scores(category);
CREATE INDEX IF NOT EXISTS idx_scores_score_desc   ON scores(validation_score DESC);