"""
Cross-Market Validator
========================
Parallel scraping of Daraz, Bikroy, and Rokomari.

Fixes from review:
  - asyncio.gather return_exceptions=True no longer silently swallows failures.
    _safe_result() logs clearly and returns an empty dict per source.
  - Daraz review scraper selector list is de-duplicated and ordered
    by reliability.
  - _extract_daraz_prices / _extract_daraz_reviews share one recursion
    pass to halve network-parse time.
  - Rokomari DOM fallback is only triggered when the interception
    got 0 prices (was always running).
"""

import re
import asyncio
from typing import Dict, List
from loguru import logger

from scrapers.base_scraper import BaseScraper
from config import DARAZ_SEARCH_URL, BIKROY_SEARCH_URL, ROKOMARI_SEARCH_URL


def _safe_result(val, source_name: str) -> Dict:
    """Convert asyncio.gather exception result into an empty dict with a clear log."""
    if isinstance(val, Exception):
        logger.error(f"{source_name} scraper failed: {type(val).__name__}: {val}")
        return {}
    return val


class MarketValidator(BaseScraper):

    async def validate(self, keyword: str) -> Dict:
        """
        Run Daraz, Bikroy, and Rokomari scrapers in parallel.
        Returns unified market_data dict — never raises.
        """
        async with self:
            daraz_data, bikroy_data, rokomari_data = await asyncio.gather(
                self._scrape_daraz(keyword),
                self._scrape_bikroy(keyword),
                self._scrape_rokomari(keyword),
                return_exceptions=True,
            )

        daraz_data    = _safe_result(daraz_data,    "Daraz")
        bikroy_data   = _safe_result(bikroy_data,   "Bikroy")
        rokomari_data = _safe_result(rokomari_data, "Rokomari")

        result = {
            "keyword":            keyword,
            "daraz_avg_price":    daraz_data.get("avg_price"),
            "daraz_rating":       daraz_data.get("avg_rating"),
            "daraz_reviews":      daraz_data.get("reviews", []),
            "rokomari_avg_price": rokomari_data.get("avg_price"),
            "rokomari_rating":    rokomari_data.get("avg_rating"),
            "rokomari_reviews":   rokomari_data.get("reviews", []),
            "bikroy_listings":    bikroy_data.get("listing_count", 0),
        }
        logger.info(
            f"Market data '{keyword}': daraz=৳{result['daraz_avg_price']}, "
            f"rokomari=৳{result['rokomari_avg_price']}, "
            f"bikroy={result['bikroy_listings']}"
        )
        return result

    # ── Daraz ─────────────────────────────────────────────

    async def _scrape_daraz(self, keyword: str) -> Dict:
        prices:  List[float] = []
        ratings: List[float] = []
        reviews: List[str]   = []

        async def intercept(response):
            url = response.url
            if not any(x in url for x in [
                "daraz.com.bd/rest/",
                "daraz.com.bd/v2/",
                "daraz.com.bd/search",
                "gql.daraz.com.bd",
                "daraz.com.bd/api",
            ]):
                return
            try:
                if "json" not in response.headers.get("content-type", ""):
                    return
                body = await response.json()
                _recurse_daraz(body, prices, ratings, reviews)
            except Exception:
                pass

        page = await self.new_page()
        page.on("response", intercept)
        try:
            await page.goto(
                f"{DARAZ_SEARCH_URL}{keyword}",
                wait_until="networkidle",
                timeout=30_000,
            )
            await self.human_delay(2000, 3500)
            await self.human_scroll(page, total_px=1200)
            await self.human_delay(1500, 2500)
        except Exception as exc:
            logger.error(f"Daraz navigation error: {exc}")
        finally:
            await page.close()

        # Review DOM fallback only when interception got nothing
        if not reviews:
            reviews = await self._scrape_daraz_reviews_page(keyword)

        avg_price  = round(sum(prices)  / len(prices),  2) if prices  else None
        avg_rating = round(sum(ratings) / len(ratings), 2) if ratings else None
        logger.info(f"Daraz '{keyword}': ৳{avg_price}, rating={avg_rating}, {len(reviews)} reviews")
        return {"avg_price": avg_price, "avg_rating": avg_rating, "reviews": reviews[:20]}

    async def _scrape_daraz_reviews_page(self, keyword: str) -> List[str]:
        reviews: List[str] = []
        page = await self.new_page()
        url = f"https://www.daraz.com.bd/catalog/?q={keyword}&sort=review"
        try:
            await page.goto(url, wait_until="networkidle", timeout=25_000)
            await self.human_delay(2000, 3000)
            # Ordered by reliability — stop after first selector that yields results
            for sel in [
                ".review-text",
                "[class*='review-text']",
                "[class*='content--']",
                ".review-content",
            ]:
                try:
                    elements = await page.query_selector_all(sel)
                    for el in elements[:15]:
                        text = (await el.inner_text()).strip()
                        if len(text) > 5:
                            reviews.append(text)
                    if reviews:
                        break       # found results — no need to try other selectors
                except Exception:
                    continue
        except Exception as exc:
            logger.debug(f"Daraz review DOM fallback error: {exc}")
        finally:
            await page.close()
        return reviews

    # ── Rokomari ──────────────────────────────────────────

    async def _scrape_rokomari(self, keyword: str) -> Dict:
        prices:  List[float] = []
        ratings: List[float] = []
        reviews: List[str]   = []

        async def intercept(response):
            if "rokomari.com" not in response.url:
                return
            try:
                if "json" not in response.headers.get("content-type", ""):
                    return
                body = await response.json()
                _recurse_rokomari(body, prices, ratings, reviews)
            except Exception:
                pass

        page = await self.new_page()
        page.on("response", intercept)
        try:
            await page.goto(
                f"{ROKOMARI_SEARCH_URL}{keyword}",
                wait_until="networkidle",
                timeout=30_000,
            )
            await self.human_delay(2000, 3500)
            await self.human_scroll(page, total_px=1000)
            await self.human_delay(1500, 2000)

            # DOM fallback only when interception found nothing
            if not prices:
                body_text = await page.inner_text("body")
                _extract_rokomari_from_text(body_text, prices, ratings)

            if not reviews:
                for sel in [".review-content", ".book-review", "[class*='review']"]:
                    try:
                        els = await page.query_selector_all(sel)
                        for el in els[:10]:
                            text = (await el.inner_text()).strip()
                            if len(text) > 5:
                                reviews.append(text)
                        if reviews:
                            break
                    except Exception:
                        continue
        except Exception as exc:
            logger.error(f"Rokomari error: {exc}")
        finally:
            await page.close()

        avg_price  = round(sum(prices)  / len(prices),  2) if prices  else None
        avg_rating = round(sum(ratings) / len(ratings), 2) if ratings else None
        logger.info(f"Rokomari '{keyword}': ৳{avg_price}, rating={avg_rating}, {len(reviews)} reviews")
        return {"avg_price": avg_price, "avg_rating": avg_rating, "reviews": reviews[:15]}

    # ── Bikroy ────────────────────────────────────────────

    async def _scrape_bikroy(self, keyword: str) -> Dict:
        count = 0
        page  = await self.new_page()
        try:
            await page.goto(
                f"{BIKROY_SEARCH_URL}{keyword}",
                wait_until="networkidle",
                timeout=30_000,
            )
            await self.human_delay(2000, 3000)
            body_text = await page.inner_text("body")

            patterns = [
                r"([\d,]+)\s*টি\s*বিজ্ঞাপন",
                r"([\d,]+)\s*ads?\s*found",
                r"([\d,]+)\s*results?",
                r"Showing\s*[\d–\-]+\s*of\s*([\d,]+)",
            ]
            for pat in patterns:
                m = re.search(pat, body_text, re.IGNORECASE)
                if m:
                    count = int(m.group(1).replace(",", ""))
                    break

            if count == 0:
                # Fallback: count ad card links
                cards = await page.query_selector_all("a[href*='/ad/']")
                count = len(cards)
        except Exception as exc:
            logger.error(f"Bikroy error: {exc}")
        finally:
            await page.close()

        logger.info(f"Bikroy '{keyword}': {count} listings")
        return {"listing_count": count}


# ── JSON payload parsers (module-level for reuse) ─────────

def _recurse_daraz(payload, prices, ratings, reviews, depth: int = 0):
    """Single-pass recursion extracts prices, ratings, AND reviews."""
    if depth > 8 or (len(prices) >= 100 and len(reviews) >= 20):
        return
    if isinstance(payload, dict):
        # Prices
        for pk in ("price", "original_price", "sale_price", "priceShow"):
            val = payload.get(pk)
            if val is not None:
                try:
                    p = float(str(val).replace(",", "").replace("৳", ""))
                    if 10 <= p <= 500_000:
                        prices.append(p)
                except (ValueError, TypeError):
                    pass
        # Ratings
        for rk in ("ratingScore", "rating", "average_rating"):
            val = payload.get(rk)
            if val is not None:
                try:
                    r = float(val)
                    if 0 < r <= 5:
                        ratings.append(r)
                except (ValueError, TypeError):
                    pass
        # Reviews
        for rev_k in ("reviewContent", "comment", "review", "content", "body", "text"):
            val = payload.get(rev_k, "")
            if isinstance(val, str) and len(val) > 5:
                reviews.append(val.strip())
        for v in payload.values():
            _recurse_daraz(v, prices, ratings, reviews, depth + 1)
    elif isinstance(payload, list):
        for item in payload[:20]:
            _recurse_daraz(item, prices, ratings, reviews, depth + 1)


def _recurse_rokomari(payload, prices, ratings, reviews, depth: int = 0):
    if depth > 8:
        return
    if isinstance(payload, dict):
        for pk in ("price", "sell_price", "regular_price", "mrp"):
            val = payload.get(pk)
            if val is not None:
                try:
                    p = float(str(val).replace(",", "").replace("৳", ""))
                    if 10 <= p <= 100_000:
                        prices.append(p)
                except (ValueError, TypeError):
                    pass
        for rk in ("rating", "avg_rating", "review_rating"):
            val = payload.get(rk)
            if val is not None:
                try:
                    r = float(val)
                    if 0 < r <= 5:
                        ratings.append(r)
                except (ValueError, TypeError):
                    pass
        for rev_k in ("review_text", "comment", "review", "body"):
            val = payload.get(rev_k, "")
            if isinstance(val, str) and len(val) > 5:
                reviews.append(val.strip())
        for v in payload.values():
            _recurse_rokomari(v, prices, ratings, reviews, depth + 1)
    elif isinstance(payload, list):
        for item in payload[:20]:
            _recurse_rokomari(item, prices, ratings, reviews, depth + 1)


def _extract_rokomari_from_text(body_text: str, prices: list, ratings: list):
    for m in re.findall(r"(?:৳|Tk\.?)\s*([\d,]+)", body_text)[:10]:
        try:
            p = float(m.replace(",", ""))
            if 10 <= p <= 100_000:
                prices.append(p)
        except ValueError:
            pass
    for m in re.findall(r"(\d+(?:\.\d+)?)\s*(?:out of|/)\s*5", body_text)[:5]:
        try:
            r = float(m)
            if 0 < r <= 5:
                ratings.append(r)
        except ValueError:
            pass