"""
Facebook Post Comment Scraper
================================
Returns Dict[ad_id → List[comment_text]].

Fixes from review:
  - Comment deduplication normalises whitespace before adding to `seen`
    (was missing near-duplicate comments that differ only in whitespace)
  - scrape_ads() catches per-ad exceptions and logs them, not just swallows
  - _click_load_more: tries selectors in priority order, returns on first hit
  - asyncio.Semaphore correctly limits concurrent browser sessions
  - min comment length raised from 2 → 4 chars to filter emoji-only noise
"""

import json
import asyncio
from typing import List, Dict
from loguru import logger

from .base_scraper import BaseScraper

_MIN_COMMENT_LEN = 4   # shorter than this is emoji-only noise


class CommentScraper(BaseScraper):

    def __init__(self, max_comments_per_post: int = 30):
        super().__init__()
        self.max_comments_per_post = max_comments_per_post

    async def scrape_post(self, post_url: str) -> List[str]:
        collected: List[str] = []
        seen:      set       = set()

        async def intercept(response):
            url = response.url
            if not (
                "CometUFICommentsProviderQuery" in url
                or ("feedback" in url and "facebook.com" in url)
                or "UFIComments" in url
                or ("graphql" in url and "facebook.com" in url)
            ):
                return
            try:
                text = await response.text()
                for line in text.splitlines():
                    line = line.strip()
                    if not line.startswith("{"):
                        continue
                    try:
                        data = json.loads(line)
                        _extract_comments(
                            data, collected, seen,
                            self.max_comments_per_post,
                        )
                    except json.JSONDecodeError:
                        continue
            except Exception as exc:
                logger.warning(f"Comment intercept error: {exc}")

        async with self:
            page = await self.new_page()
            page.on("response", intercept)
            logger.info(f"Scraping comments: {post_url[:70]}")

            try:
                await page.goto(post_url, wait_until="networkidle", timeout=60_000)
            except Exception as exc:
                logger.error(f"Comment page load error: {exc}")
                await page.close()
                return []

            await self.human_delay(2000, 3500)

            for attempt in range(4):
                if len(collected) >= self.max_comments_per_post:
                    break
                await self.human_scroll(page, total_px=600)
                await _click_load_more(page)
                await self.human_delay(1500, 2500)
                logger.debug(f"Attempt {attempt + 1}/4 — {len(collected)} comments")

            await page.close()

        logger.success(f"Collected {len(collected)} comments from {post_url[:50]}")
        return collected[: self.max_comments_per_post]

    async def scrape_ads(
        self,
        ads:         List[Dict],
        concurrency: int = 2,
    ) -> Dict[str, List[str]]:
        """
        Scrape comments for multiple ads concurrently.
        Returns {ad_id: [comment_text, ...]}.
        Per-ad failures are logged and return an empty list (pipeline continues).
        """
        results:   Dict[str, List[str]] = {}
        semaphore  = asyncio.Semaphore(concurrency)

        async def scrape_one(ad: Dict):
            ad_id    = ad.get("ad_id", "")
            post_url = ad.get("post_url") or ad.get("landing_url") or ""

            if not post_url:
                results[ad_id] = []
                return

            async with semaphore:
                try:
                    comments       = await self.scrape_post(post_url)
                    results[ad_id] = comments
                except Exception as exc:
                    logger.error(f"Comment scrape failed for ad {ad_id}: {exc}")
                    results[ad_id] = []

        await asyncio.gather(*[scrape_one(ad) for ad in ads])
        return results


# ── Helpers ───────────────────────────────────────────────

def _extract_comments(
    payload:   object,
    collected: List[str],
    seen:      set,
    max_count: int,
    depth:     int = 0,
):
    if depth > 12 or len(collected) >= max_count:
        return

    if isinstance(payload, dict):
        body = payload.get("body") or payload.get("message")
        if isinstance(body, dict):
            text = " ".join(body.get("text", "").split())   # normalise whitespace
            if len(text) >= _MIN_COMMENT_LEN and text not in seen:
                seen.add(text)
                collected.append(text)
        for value in payload.values():
            _extract_comments(value, collected, seen, max_count, depth + 1)

    elif isinstance(payload, list):
        for item in payload:
            _extract_comments(item, collected, seen, max_count, depth + 1)


async def _click_load_more(page) -> bool:
    """Click the 'load more comments' button if visible. Returns True on success."""
    selectors = [
        # Bengali first — most users will be on BD locale
        "text=আরও মন্তব্য দেখুন",
        "text=View more comments",
        "text=Load more comments",
        "[data-testid='UFI2CommentsPagerRenderer/pager_depth_0']",
    ]
    for sel in selectors:
        try:
            btn = page.locator(sel).first
            if await btn.is_visible(timeout=2000):
                await btn.click()
                await asyncio.sleep(1.5)
                return True
        except Exception:
            continue
    return False