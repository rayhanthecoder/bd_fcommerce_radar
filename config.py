"""
Configuration
==============
Fail-fast on missing required env vars.
All settings loaded once at import time.
"""

from dotenv import load_dotenv
import os
import sys

load_dotenv()


def _require(key: str) -> str:
    """Exit immediately with a clear message if a required var is missing."""
    val = os.getenv(key, "").strip()
    if not val:
        print(
            f"\n[FATAL] Required environment variable '{key}' is not set.\n"
            f"  Copy .env.example → .env and fill in the values.\n",
            file=sys.stderr,
        )
        sys.exit(1)
    return val


def _int(key: str, default: int) -> int:
    try:
        return int(os.getenv(key, str(default)))
    except ValueError:
        print(f"[WARNING] {key} is not a valid integer — using default {default}", file=sys.stderr)
        return default


# ── Database ──────────────────────────────────────────────
DB_HOST     = os.getenv("DB_HOST", "localhost")
DB_PORT     = os.getenv("DB_PORT", "5432")
DB_NAME     = os.getenv("DB_NAME", "fcommerce_radar")
DB_USER     = os.getenv("DB_USER", "postgres")
DB_PASSWORD = os.getenv("DB_PASSWORD", "")

if DB_HOST.startswith("/"):
    # Unix socket (Postgres.app on Mac)
    DATABASE_URL = f"postgresql://{DB_USER}@/{DB_NAME}?host={DB_HOST}"
else:
    DATABASE_URL = f"postgresql://{DB_USER}:{DB_PASSWORD}@{DB_HOST}:{DB_PORT}/{DB_NAME}"

# ── Ollama ────────────────────────────────────────────────
OLLAMA_HOST  = os.getenv("OLLAMA_HOST", "http://localhost:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3")

# ── Playwright ────────────────────────────────────────────
HEADLESS  = os.getenv("HEADLESS", "true").lower() == "true"
SLOW_MO   = _int("SLOW_MO", 50)
PROXY_URL = os.getenv("PROXY_URL", "").strip() or None   # empty string → None

# ── Scraping targets ──────────────────────────────────────
FB_AD_LIBRARY_URL           = "https://www.facebook.com/ads/library/"
DARAZ_SEARCH_URL            = "https://www.daraz.com.bd/catalog/?q="
BIKROY_SEARCH_URL           = "https://bikroy.com/bn/ads/bangladesh?q="
ROKOMARI_SEARCH_URL         = "https://www.rokomari.com/book?term="
GOOGLE_ADS_TRANSPARENCY_URL = "https://adstransparency.google.com/?region=BD&format=VIDEO&q="

# ── Pipeline defaults ─────────────────────────────────────
DEFAULT_FB_LIMIT = _int("DEFAULT_FB_LIMIT", 20)
DEFAULT_YT_LIMIT = _int("DEFAULT_YT_LIMIT", 10)
MAX_COMMENTS     = _int("MAX_COMMENTS", 25)

# ── Price sanity bounds for landing page extractor ────────
PRICE_MIN_BDT = _int("PRICE_MIN_BDT", 10)
PRICE_MAX_BDT = _int("PRICE_MAX_BDT", 200_000)