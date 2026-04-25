"""
Facebook Ad Library Scraper
=============================
GraphQL / NDJSON network interception.

Fixes from review:
  - Response filter uses a compiled set of substrings — avoids repeated
    string concatenation on every response event
  - _parse_graphql_response handles JSONDecodeError per-line without
    swallowing legitimate non-JSON lines
  - days_active clamped to 0..3650 (10 years) — prevents absurd values
    from bad timestamps
  - _parse_page_source_fallback uses a safer JSON block regex
  - All date/time parsing isolated in _parse_start_date() helper
    (was duplicated inline)
  - ad_text extraction tries multiple keys in a defined priority order
"""

import json
import asyncio
from datetime import date, datetime
from typing import List, Dict, Optional
from urllib.parse import quote
from loguru import logger

from .base_scraper import BaseScraper
from config import FB_AD_LIBRARY_URL

# Pre-built set for O(1) membership checks in the response handler
_FB_API_SUBSTRINGS = frozenset([
    "facebook.com/api/graphql",
    "facebook.com/ads/library/async",
    "graph.facebook.com",
])

_MAX_DAYS = 3650   # cap at 10 years — bad timestamps can produce huge values


def _parse_start_date(payload: dict) -> tuple[Optional[date], int]:
    """
    Extract start_date and days_active from a payload dict.
    Returns (start_date, days_active). days_active is clamped to [0, _MAX_DAYS].
    """
    for key in ("ad_delivery_start_time", "startDate", "start_date"):
        val = payload.get(key)
        if not val:
            continue
        try:
            ts         = int(val)
            start_date = datetime.fromtimestamp(ts).date()
            days       = (date.today() - start_date).days
            return start_date, max(0, min(days, _MAX_DAYS))
        except (ValueError, TypeError, OSError):
            pass
    return None, 0


class FacebookAdScraper(BaseScraper):

    def __init__(self, keyword: str, country: str = "BD", limit: int = 30):
        super().__init__()
        self.keyword   = keyword
        self.country   = country
        self.limit     = limit
        self._results: List[Dict] = []
        self._seen_ids: set       = set()

    async def scrape(self) -> List[Dict]:
        async with self:
            page = await self.new_page()

            async def handle_response(response):
                url = response.url
                if not any(sub in url for sub in _FB_API_SUBSTRINGS):
                    return
                try:
                    ct = response.headers.get("content-type", "")
                    if "json" not in ct and "javascript" not in ct:
                        return
                    text = await response.text()
                    self._parse_graphql_response(text)
                except Exception as exc:
                    logger.debug(f"FB response parse skip: {exc}")

            page.on("response", handle_response)

            url = (
                f"{FB_AD_LIBRARY_URL}"
                f"?active_status=active"
                f"&ad_type=ALL"
                f"&country={self.country}"
                f"&q={quote(self.keyword)}"
                f"&search_type=keyword_unordered"
                f"&media_type=all"
            )

            logger.info(f"Facebook Ad Library: '{self.keyword}'")
            try:
                await page.goto(url, wait_until="networkidle", timeout=60_000)
            except Exception:
                await page.goto(url, wait_until="domcontentloaded", timeout=60_000)

            await self.human_delay(3000, 5000)
            await self.human_mouse_move(page)

            for scroll_round in range(8):
                await self.human_scroll(page, total_px=1400)
                await self.human_delay(2000, 3500)
                logger.debug(f"Scroll {scroll_round + 1}/8 — {len(self._results)} ads")
                if len(self._results) >= self.limit:
                    break

            if not self._results:
                logger.warning("Interception got 0 ads — trying page source fallback")
                content = await page.content()
                self._parse_page_source_fallback(content)

            await page.close()

        result = self._results[: self.limit]
        logger.success(f"Facebook: {len(result)} ads for '{self.keyword}'")
        return result

    # ── GraphQL response parser ───────────────────────────

    def _parse_graphql_response(self, text: str):
        for line in text.splitlines():
            line = line.strip()
            if not line or not line.startswith("{"):
                continue
            try:
                data = json.loads(line)
                self._extract_ads_from_payload(data)
            except json.JSONDecodeError:
                continue   # non-JSON lines are normal in mixed responses

    def _extract_ads_from_payload(self, payload, depth: int = 0):
        if depth > 10 or len(self._results) >= self.limit:
            return

        if isinstance(payload, dict):
            ad_id = (
                payload.get("ad_archive_id")
                or payload.get("adArchiveID")
                or payload.get("id")
            )
            page_name = (
                payload.get("page_name")
                or payload.get("pageName")
                or payload.get("advertiser_name")
            )

            if ad_id and page_name and str(ad_id) not in self._seen_ids:
                self._seen_ids.add(str(ad_id))

                # Ad text — try snapshot first, then root-level keys
                body     = payload.get("snapshot", {}) or payload
                ad_text  = ""
                for key in ("body", "link_description", "title", "caption"):
                    val = body.get(key, "")
                    if isinstance(val, dict):
                        val = val.get("text", "")
                    if val:
                        ad_text = str(val)
                        break

                # Landing URL
                landing_url = ""
                for key in ("link_url", "cta_link", "website_url"):
                    val = body.get(key, "")
                    if isinstance(val, str) and val.startswith("http"):
                        landing_url = val
                        break

                start_date, days_active = _parse_start_date(payload)

                self._results.append({
                    "ad_id":       str(ad_id),
                    "advertiser":  page_name,
                    "ad_text":     ad_text,
                    "landing_url": landing_url,
                    "start_date":  start_date,
                    "days_active": days_active,
                })
                logger.debug(f"FB Ad: [{ad_id}] {page_name} ({days_active}d)")

            for v in payload.values():
                self._extract_ads_from_payload(v, depth + 1)

        elif isinstance(payload, list):
            for item in payload[:50]:
                self._extract_ads_from_payload(item, depth + 1)

    # ── Page source fallback ──────────────────────────────

    def _parse_page_source_fallback(self, content: str):
        import re

        # Try to find JSON objects that look like ad entries
        json_pattern = re.compile(
            r'\{"ad_archive_id"\s*:\s*"?\d+"?[^}]{0,2000}\}',
            re.DOTALL,
        )
        for match in json_pattern.finditer(content):
            if len(self._results) >= self.limit:
                break
            try:
                data = json.loads(match.group())
                self._extract_ads_from_payload(data)
            except json.JSONDecodeError:
                continue

        # Simpler regex fallback when JSON blocks aren't parseable
        if not self._results:
            ad_ids      = re.findall(r'"ad_archive_id"\s*:\s*"?(\d+)"?',          content)
            page_names  = re.findall(r'"page_name"\s*:\s*"([^"]+)"',               content)
            start_dates = re.findall(r'"ad_delivery_start_time"\s*:\s*"?(\d+)"?',  content)
            link_urls   = re.findall(r'"link_url"\s*:\s*"([^"]+)"',                content)

            for i, ad_id in enumerate(ad_ids[: self.limit]):
                if ad_id in self._seen_ids:
                    continue
                self._seen_ids.add(ad_id)

                landing_url = link_urls[i] if i < len(link_urls) else ""
                start_date, days_active = None, 0

                if i < len(start_dates):
                    try:
                        ts         = int(start_dates[i])
                        start_date = datetime.fromtimestamp(ts).date()
                        days_active = max(0, min((date.today() - start_date).days, _MAX_DAYS))
                    except (ValueError, OSError):
                        pass

                self._results.append({
                    "ad_id":       ad_id,
                    "advertiser":  page_names[i] if i < len(page_names) else "Unknown",
                    "ad_text":     "",
                    "landing_url": landing_url,
                    "start_date":  start_date,
                    "days_active": days_active,
                })


if __name__ == "__main__":
    async def main():
        scraper = FacebookAdScraper(keyword="পাঞ্জাবি", limit=10)
        ads = await scraper.scrape()
        for ad in ads:
            print(f"[{ad['days_active']:>4}d] {ad['advertiser'][:30]:<30} {ad['ad_text'][:50]}")
    asyncio.run(main())