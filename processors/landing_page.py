"""
Landing Page Data Extractor — 4-Level Waterfall
=================================================
Level 1: Shopify JSON API
Level 2: WooCommerce REST API
Level 3: SEO Schema (ld+json)
Level 4: Regex fallback

Fixes from review:
  - PRICE_MIN / PRICE_MAX pulled from config (configurable via .env)
  - _try_regex: Counter.most_common guarded (was implicitly safe but confusing)
  - _try_shopify: handle invalid handle more gracefully
  - Result dict always has all keys (no KeyError surprises downstream)
"""

import re
import json
import httpx
from collections import Counter
from bs4 import BeautifulSoup
from typing import Optional, Dict
from urllib.parse import urlparse
from loguru import logger

from utils.retry import async_retry
from config import PRICE_MIN_BDT, PRICE_MAX_BDT

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/125.0.0.0 Safari/537.36"
    ),
    "Accept":          "text/html,application/xhtml+xml,*/*;q=0.8",
    "Accept-Language": "bn-BD,bn;q=0.9,en-US;q=0.8",
}
_TIMEOUT = 15


class LandingPageExtractor:

    async def extract(self, url: str) -> Dict:
        result = {
            "url":           url,
            "price_bdt":     None,
            "stock_status":  "unknown",
            "platform_type": None,
        }
        base = _base_url(url)

        # Waterfall — stop at first success
        for attempt_fn, platform in [
            (lambda: self._try_shopify(base, url),  "shopify"),
            (lambda: self._try_woocommerce(base),    "woocommerce"),
        ]:
            try:
                data = await attempt_fn()
            except Exception:
                data = None
            if data:
                result.update(data, platform_type=platform)
                return result

        html = await self._fetch_html(url)
        if html:
            for parser_fn, platform in [
                (_try_schema, "schema"),
                (_try_regex,  "regex"),
            ]:
                data = parser_fn(html)
                if data:
                    result.update(data, platform_type=platform)
                    return result

        logger.warning(f"All extraction levels failed: {url}")
        return result

    @async_retry(max_attempts=2, base_delay=1.0,
                 exceptions=(httpx.TimeoutException, httpx.ConnectError))
    async def _try_shopify(self, base_url: str, full_url: str) -> Optional[Dict]:
        try:
            async with httpx.AsyncClient(headers=_HEADERS, timeout=_TIMEOUT, follow_redirects=True) as client:
                handle = _extract_shopify_handle(full_url)
                if handle:
                    r = await client.get(f"{base_url}/products/{handle}.json")
                    if r.status_code == 200:
                        return _parse_shopify_product(r.json().get("product", {}))
                r = await client.get(f"{base_url}/products.json?limit=1")
                if r.status_code != 200:
                    return None
                products = r.json().get("products", [])
                return _parse_shopify_product(products[0]) if products else None
        except Exception as exc:
            logger.debug(f"Shopify failed [{base_url}]: {exc}")
            return None

    @async_retry(max_attempts=2, base_delay=1.0,
                 exceptions=(httpx.TimeoutException, httpx.ConnectError))
    async def _try_woocommerce(self, base_url: str) -> Optional[Dict]:
        try:
            async with httpx.AsyncClient(headers=_HEADERS, timeout=_TIMEOUT, follow_redirects=True) as client:
                r = await client.get(
                    f"{base_url}/wp-json/wc/store/products",
                    params={"per_page": 1},
                )
            if r.status_code != 200:
                return None
            products = r.json()
            if not products:
                return None
            p         = products[0]
            raw_price = p.get("prices", {}).get("price", "0")
            price_str = re.sub(r"[^\d.]", "", str(raw_price))
            price     = float(price_str) if price_str else 0.0
            if price > PRICE_MAX_BDT:
                price /= 100    # WooCommerce sometimes stores in subunits
            if not _valid_price(price):
                return None
            stock = "in_stock" if p.get("is_in_stock") else "out_of_stock"
            return {"price_bdt": price, "stock_status": stock}
        except Exception as exc:
            logger.debug(f"WooCommerce failed [{base_url}]: {exc}")
            return None

    @async_retry(max_attempts=2, base_delay=1.5,
                 exceptions=(httpx.TimeoutException, httpx.ConnectError))
    async def _fetch_html(self, url: str) -> Optional[str]:
        try:
            async with httpx.AsyncClient(headers=_HEADERS, timeout=_TIMEOUT, follow_redirects=True) as client:
                r = await client.get(url)
            return r.text
        except Exception as exc:
            logger.warning(f"HTML fetch failed [{url}]: {exc}")
            return None


# ── Schema parser ─────────────────────────────────────────

def _try_schema(html: str) -> Optional[Dict]:
    try:
        soup    = BeautifulSoup(html, "lxml")
        scripts = soup.find_all("script", {"type": "application/ld+json"})
        for script in scripts:
            try:
                raw   = json.loads(script.string or "")
                items = (
                    raw.get("@graph", [raw]) if isinstance(raw, dict)
                    else (raw if isinstance(raw, list) else [raw])
                )
                for item in items:
                    result = _parse_schema_item(item)
                    if result:
                        return result
            except Exception:
                continue
    except Exception:
        pass
    return None


def _parse_schema_item(item: dict) -> Optional[Dict]:
    if not isinstance(item, dict):
        return None
    if item.get("@type", "") not in ("Product", "Offer"):
        return None
    offers = item.get("offers", item)
    if isinstance(offers, list):
        offers = offers[0] if offers else {}
    try:
        price = float(str(offers.get("price", 0)).replace(",", "") or 0)
    except (ValueError, TypeError):
        return None
    if not _valid_price(price):
        return None
    avail = offers.get("availability", "")
    stock = "in_stock" if "InStock" in avail else "out_of_stock"
    return {"price_bdt": price, "stock_status": stock}


# ── Regex fallback ────────────────────────────────────────

def _try_regex(html: str) -> Optional[Dict]:
    patterns = [
        r"৳\s*([\d,]+(?:\.\d+)?)",
        r"(?:Tk|TK)\.?\s*([\d,]+(?:\.\d+)?)",
        r"BDT\s*([\d,]+(?:\.\d+)?)",
    ]
    candidates: list = []
    for pat in patterns:
        for m in re.findall(pat, html):
            try:
                v = float(m.replace(",", ""))
                if _valid_price(v):
                    candidates.append(v)
            except ValueError:
                pass

    if not candidates:
        return None

    # Most common valid price is most likely the product price
    price = Counter(candidates).most_common(1)[0][0]
    return {"price_bdt": price, "stock_status": "unknown"}


# ── Helpers ───────────────────────────────────────────────

def _base_url(url: str) -> str:
    p = urlparse(url)
    return f"{p.scheme}://{p.netloc}"


def _valid_price(price: float) -> bool:
    return PRICE_MIN_BDT <= price <= PRICE_MAX_BDT


def _extract_shopify_handle(url: str) -> Optional[str]:
    parts = urlparse(url).path.rstrip("/").split("/")
    try:
        idx = parts.index("products")
        if idx + 1 < len(parts):
            return parts[idx + 1].split("?")[0] or None
    except ValueError:
        pass
    return None


def _parse_shopify_product(product: dict) -> Optional[Dict]:
    variants = product.get("variants", [])
    if not variants:
        return None
    variant = variants[0]
    try:
        price = float(str(variant.get("price", 0)).replace(",", "") or 0)
    except (ValueError, TypeError):
        return None
    if not _valid_price(price):
        return None
    qty      = variant.get("inventory_quantity")
    in_stock = qty is None or qty > 0
    return {"price_bdt": price, "stock_status": "in_stock" if in_stock else "out_of_stock"}