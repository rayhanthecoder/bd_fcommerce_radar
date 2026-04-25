"""
YouTube Ads Scraper
=====================
Google Ads Transparency Center — network interception.

Fixes from review:
  - days_active clamped to [0, 3650] (shared constant, same as facebook_ads)
  - Format code mapping extracted to a module-level constant
  - _extract_ads() stops recursing when limit is reached (was continuing)
  - end_date parsing wrapped in the same try/except structure as start_date
  - Response filter uses frozenset for O(1) checks
  - Google's )]}' JSON prefix stripped safely
"""

import json
import asyncio
from datetime import date, datetime
from typing import List, Dict, Optional
from urllib.parse import quote
from loguru import logger

from .base_scraper import BaseScraper

_SEARCH_URL = "https://adstransparency.google.com/?region=BD&format=VIDEO&q="

_TRANSPARENCY_SUBSTRINGS = frozenset([
    "adstransparency.google.com",
    "ads.google.com/transparency",
    "googleadservices.com",
])

# Google format integer codes → human-readable label
_FORMAT_CODES = {1: "pre-roll", 2: "bumper", 3: "non-skippable"}

_MAX_DAYS = 3650   # 10 years — same cap as facebook_ads


def _parse_date_field(val) -> Optional[date]:
    """Parse a date from an int (ms timestamp), digit string, or ISO string."""
    if val is None:
        return None
    try:
        if isinstance(val, (int, float)):
            return datetime.fromtimestamp(val / 1000).date()
        if isinstance(val, str):
            if val.isdigit():
                return datetime.fromtimestamp(int(val) / 1000).date()
            return datetime.fromisoformat(val).date()
    except (ValueError, OSError):
        pass
    return None


class YouTubeAdScraper(BaseScraper):

    def __init__(self, keyword: str, limit: int = 20):
        super().__init__()
        self.keyword   = keyword
        self.limit     = limit
        self._results: List[Dict] = []
        self._seen_ids: set       = set()

    async def scrape(self) -> List[Dict]:
        async with self:
            page = await self.new_page()

            async def handle_response(response):
                url = response.url
                if not any(sub in url for sub in _TRANSPARENCY_SUBSTRINGS):
                    return
                try:
                    ct = response.headers.get("content-type", "")
                    if "json" not in ct:
                        return
                    text = await response.text()
                    # Google wraps JSON in )]}'\n — strip it
                    clean = text.lstrip(")]}'\n").strip()
                    if not clean.startswith("{"):
                        return
                    data = json.loads(clean)
                    self._extract_ads(data)
                except Exception as exc:
                    logger.debug(f"YT intercept skip: {exc}")

            page.on("response", handle_response)

            logger.info(f"Google Ads Transparency: '{self.keyword}'")
            url = f"{_SEARCH_URL}{quote(self.keyword)}"
            try:
                await page.goto(url, wait_until="networkidle", timeout=60_000)
            except Exception:
                await page.goto(url, wait_until="domcontentloaded", timeout=45_000)

            await self.human_delay(3000, 5000)

            for scroll_round in range(6):
                await self.human_scroll(page, total_px=1200)
                await self.human_delay(2000, 3000)
                logger.debug(f"Scroll {scroll_round + 1}/6 — {len(self._results)} YT ads")
                if len(self._results) >= self.limit:
                    break

            await page.close()

        result = self._results[: self.limit]
        logger.success(f"YouTube: {len(result)} ads for '{self.keyword}'")
        return result

    def _extract_ads(self, payload, depth: int = 0):
        if depth > 12 or len(self._results) >= self.limit:
            return

        if isinstance(payload, dict):
            ad_id = (
                payload.get("adId")
                or payload.get("id")
                or payload.get("creative_id")
            )
            advertiser = (
                payload.get("advertiserName")
                or payload.get("advertiser_name")
                or payload.get("brandName")
            )

            if ad_id and advertiser and str(ad_id) not in self._seen_ids:
                self._seen_ids.add(str(ad_id))

                # Ad format — may be an int code or a string
                raw_format = payload.get("adFormat") or payload.get("format", "")
                if isinstance(raw_format, int):
                    ad_format = _FORMAT_CODES.get(raw_format, "video")
                else:
                    ad_format = str(raw_format) or "video"

                # URLs
                video_url, thumbnail_url, landing_url = "", "", ""
                for key in ("videoUrl", "video_url", "youtubeUrl"):
                    if payload.get(key):
                        video_url = payload[key]; break
                for key in ("thumbnailUrl", "thumbnail_url", "imageUrl"):
                    if payload.get(key):
                        thumbnail_url = payload[key]; break
                for key in ("destinationUrl", "finalUrl", "displayUrl", "ctaUrl", "landingPage"):
                    val = payload.get(key, "")
                    if isinstance(val, str) and val.startswith("http"):
                        landing_url = val; break

                # Dates
                start_date, end_date, days_active = None, None, 0
                for key in ("startDate", "start_date", "firstShown"):
                    sd = _parse_date_field(payload.get(key))
                    if sd:
                        start_date  = sd
                        days_active = max(0, min((date.today() - sd).days, _MAX_DAYS))
                        break
                for key in ("endDate", "end_date", "lastShown"):
                    ed = _parse_date_field(payload.get(key))
                    if ed:
                        end_date = ed; break

                cta_text = payload.get("ctaText") or payload.get("cta_text") or ""

                self._results.append({
                    "ad_id":        str(ad_id),
                    "advertiser":   advertiser,
                    "platform":     "youtube",
                    "ad_format":    ad_format,
                    "video_url":    video_url,
                    "thumbnail_url": thumbnail_url,
                    "landing_url":  landing_url,
                    "cta_text":     cta_text,
                    "start_date":   start_date,
                    "end_date":     end_date,
                    "days_active":  days_active,
                })
                logger.debug(f"YT Ad: [{ad_id}] {advertiser} ({ad_format}, {days_active}d)")

            for v in payload.values():
                self._extract_ads(v, depth + 1)

        elif isinstance(payload, list):
            for item in payload[:30]:
                self._extract_ads(item, depth + 1)


if __name__ == "__main__":
    async def main():
        scraper = YouTubeAdScraper(keyword="পাঞ্জাবি", limit=10)
        ads = await scraper.scrape()
        for ad in ads:
            print(f"[{ad['ad_format']:12}] [{ad['days_active']:>4}d] "
                  f"{ad['advertiser'][:30]} → {ad['landing_url'][:50]}")
    asyncio.run(main())