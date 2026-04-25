"""
Database Models
================
Changes from original:
  - Thread-safe init_db() — idempotent, uses a lock
  - get_db() auto-commits on clean exit; callers don't need db.commit()
  - Score: UniqueConstraint on product_id (prevents duplicate rows on --force)
  - ReviewAnalysis: UniqueConstraint on (product_id, source)
  - All relationships use explicit cascade settings
"""

from contextlib import contextmanager
from threading import Lock
from sqlalchemy import (
    create_engine, Column, Integer, String, Text,
    Numeric, Date, DateTime, ForeignKey, JSON, UniqueConstraint,
)
from sqlalchemy.orm import declarative_base, relationship, sessionmaker
from datetime import datetime, timezone

Base = declarative_base()

_engine       = None
_SessionLocal = None
_init_lock    = Lock()


def _utcnow() -> datetime:
    """Timezone-aware UTC timestamp — avoids DeprecationWarning from datetime.utcnow()."""
    return datetime.now(timezone.utc)


def init_db(database_url: str = None) -> None:
    """
    Initialize the database engine and create all tables.
    Idempotent — safe to call multiple times (subsequent calls are no-ops).
    Thread-safe.
    """
    global _engine, _SessionLocal
    with _init_lock:
        if _engine is not None:
            return                          # already initialized
        from config import DATABASE_URL
        url = database_url or DATABASE_URL
        _engine = create_engine(
            url,
            pool_size=5,
            max_overflow=10,
            pool_timeout=30,
            pool_recycle=1800,
            echo=False,
        )
        _SessionLocal = sessionmaker(bind=_engine, autocommit=False, autoflush=False)
        Base.metadata.create_all(_engine)


def get_engine():
    if _engine is None:
        raise RuntimeError("Call init_db() before get_engine().")
    return _engine


@contextmanager
def get_db():
    """
    Yield a SQLAlchemy session.
    - Commits automatically on clean exit.
    - Rolls back on exception, then re-raises.
    - Always closes the session.
    """
    if _SessionLocal is None:
        raise RuntimeError("Call init_db() before get_db().")
    db = _SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass    # don't mask the original exception with a rollback error
        raise
    finally:
        db.close()


# ── ORM Models ────────────────────────────────────────────

class Product(Base):
    __tablename__ = "products"

    id         = Column(Integer, primary_key=True)
    keyword    = Column(String(255), nullable=False, index=True)
    name       = Column(Text)
    source_url = Column(Text)
    platform   = Column(String(50))
    created_at = Column(DateTime(timezone=True), default=_utcnow)

    ads             = relationship("Ad",             back_populates="product", cascade="all, delete-orphan")
    youtube_ads     = relationship("YouTubeAd",      back_populates="product", cascade="all, delete-orphan")
    market          = relationship("MarketData",     back_populates="product", cascade="all, delete-orphan")
    review_analyses = relationship("ReviewAnalysis", back_populates="product", cascade="all, delete-orphan")
    score           = relationship("Score",          back_populates="product", cascade="all, delete-orphan", uselist=False)


class Ad(Base):
    __tablename__ = "ads"

    id          = Column(Integer, primary_key=True)
    product_id  = Column(Integer, ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    ad_id       = Column(String(255), unique=True, nullable=False)
    advertiser  = Column(Text)
    start_date  = Column(Date)
    days_active = Column(Integer, default=0)
    ad_text     = Column(Text)
    landing_url = Column(Text)
    scraped_at  = Column(DateTime(timezone=True), default=_utcnow)

    product      = relationship("Product",     back_populates="ads")
    landing_page = relationship("LandingPage", back_populates="ad",      cascade="all, delete-orphan")
    comments     = relationship("Comment",     back_populates="ad",      cascade="all, delete-orphan")


class YouTubeAd(Base):
    __tablename__ = "youtube_ads"

    id            = Column(Integer, primary_key=True)
    product_id    = Column(Integer, ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    ad_id         = Column(String(255), unique=True, nullable=False)
    advertiser    = Column(Text)
    ad_format     = Column(String(50))
    video_url     = Column(Text)
    thumbnail_url = Column(Text)
    landing_url   = Column(Text)
    cta_text      = Column(Text)
    start_date    = Column(Date)
    end_date      = Column(Date)
    days_active   = Column(Integer, default=0)
    scraped_at    = Column(DateTime(timezone=True), default=_utcnow)

    product = relationship("Product", back_populates="youtube_ads")


class LandingPage(Base):
    __tablename__ = "landing_pages"

    id            = Column(Integer, primary_key=True)
    ad_id         = Column(Integer, ForeignKey("ads.id", ondelete="CASCADE"), nullable=False)
    url           = Column(Text)
    price_bdt     = Column(Numeric(10, 2))
    stock_status  = Column(String(50))
    platform_type = Column(String(50))
    scraped_at    = Column(DateTime(timezone=True), default=_utcnow)

    ad = relationship("Ad", back_populates="landing_page")


class MarketData(Base):
    __tablename__ = "market_data"

    id                 = Column(Integer, primary_key=True)
    product_id         = Column(Integer, ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    daraz_avg_price    = Column(Numeric(10, 2))
    daraz_rating       = Column(Numeric(3, 2))
    rokomari_avg_price = Column(Numeric(10, 2))
    rokomari_rating    = Column(Numeric(3, 2))
    bikroy_listings    = Column(Integer, default=0)
    scraped_at         = Column(DateTime(timezone=True), default=_utcnow)

    product = relationship("Product", back_populates="market")


class Comment(Base):
    __tablename__ = "comments"

    id           = Column(Integer, primary_key=True)
    ad_id        = Column(Integer, ForeignKey("ads.id", ondelete="CASCADE"), nullable=False)
    comment_text = Column(Text)
    intent       = Column(String(50))
    confidence   = Column(Numeric(4, 3))
    analyzed_at  = Column(DateTime(timezone=True), default=_utcnow)

    ad = relationship("Ad", back_populates="comments")


class ReviewAnalysis(Base):
    __tablename__ = "review_analysis"
    __table_args__ = (
        UniqueConstraint("product_id", "source", name="uq_review_product_source"),
    )

    id             = Column(Integer, primary_key=True)
    product_id     = Column(Integer, ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    source         = Column(String(50), nullable=False)   # 'daraz' | 'rokomari'
    total_reviews  = Column(Integer, default=0)
    quality_score  = Column(Numeric(5, 2))
    rto_risk       = Column(String(20))
    alert_message  = Column(Text)
    positive_pct   = Column(Numeric(5, 2))
    negative_pct   = Column(Numeric(5, 2))
    quality_issues = Column(JSON)
    analyzed_at    = Column(DateTime(timezone=True), default=_utcnow)

    product = relationship("Product", back_populates="review_analyses")


class Score(Base):
    __tablename__ = "scores"
    __table_args__ = (
        UniqueConstraint("product_id", name="uq_scores_product"),
    )

    id                   = Column(Integer, primary_key=True)
    product_id           = Column(Integer, ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    validation_score     = Column(Numeric(5, 2))
    ad_longevity_score   = Column(Numeric(5, 2))
    intent_score         = Column(Numeric(5, 2))
    price_score          = Column(Numeric(5, 2))
    saturation_score     = Column(Numeric(5, 2))
    review_quality_score = Column(Numeric(5, 2))
    rto_risk             = Column(String(20))
    category             = Column(String(50))
    scored_at            = Column(DateTime(timezone=True), default=_utcnow)

    product = relationship("Product", back_populates="score")