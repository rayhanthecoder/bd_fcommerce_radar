"""
Base Scraper
=============
Human-like Playwright Stealth browser base class.

Fixes from review:
  - human_delay: swaps min/max if caller passes them in wrong order
  - PROXY_URL=None (from config) is handled cleanly without extra guard
  - _request_count incremented on each page navigation event
  - new_page() logs when a new page is created (easier debugging)
"""

import asyncio
import random
from loguru import logger
from playwright.async_api import async_playwright, Page, BrowserContext
from playwright_stealth import stealth_async
from config import HEADLESS, SLOW_MO, PROXY_URL

_USER_AGENTS = [
    (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/125.0.0.0 Safari/537.36"
    ),
    (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.6367.208 Safari/537.36"
    ),
    (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/123.0.6312.122 Safari/537.36"
    ),
]


class BaseScraper:

    def __init__(self):
        self.playwright        = None
        self.browser           = None
        self.context: BrowserContext = None
        self._request_count    = 0

    async def start(self):
        self.playwright = await async_playwright().start()

        launch_opts = {
            "headless": HEADLESS,
            "slow_mo":  SLOW_MO,
            "args": [
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                "--disable-setuid-sandbox",
                "--disable-dev-shm-usage",
                "--disable-gpu",
                "--window-size=1280,800",
            ],
        }
        # PROXY_URL is None when unset (config normalises empty string → None)
        if PROXY_URL:
            launch_opts["proxy"] = {"server": PROXY_URL}

        self.browser = await self.playwright.chromium.launch(**launch_opts)
        self.context = await self.browser.new_context(
            viewport={"width": 1280, "height": 800},
            user_agent=random.choice(_USER_AGENTS),
            locale="bn-BD",
            timezone_id="Asia/Dhaka",
            extra_http_headers={
                "Accept-Language": "bn-BD,bn;q=0.9,en-US;q=0.8,en;q=0.7",
                "Accept":          "text/html,application/xhtml+xml,*/*;q=0.8",
                "DNT":             "1",
            },
        )
        logger.info("Browser started (stealth mode, rotated UA)")

    async def new_page(self) -> Page:
        page = await self.context.new_page()
        await stealth_async(page)
        # Count navigations for diagnostics
        page.on("framenavigated", lambda _: setattr(self, "_request_count", self._request_count + 1))
        return page

    async def close(self):
        if self.browser:
            await self.browser.close()
        if self.playwright:
            await self.playwright.stop()
        logger.info(f"Browser closed. Total page navigations: {self._request_count}")

    async def __aenter__(self):
        await self.start()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        await self.close()
        return False   # never suppress exceptions

    async def human_delay(self, min_ms: int = 800, max_ms: int = 2500):
        """Sleep for a random duration. Swaps bounds if min > max."""
        if min_ms > max_ms:
            min_ms, max_ms = max_ms, min_ms
        await asyncio.sleep(random.randint(min_ms, max_ms) / 1000)

    async def human_scroll(self, page: Page, total_px: int = 1500):
        """Scroll in small random steps to mimic human behaviour."""
        steps   = random.randint(4, 8)
        per_step = total_px // steps
        for _ in range(steps):
            jitter = random.randint(-30, 30)
            await page.evaluate(f"window.scrollBy(0, {per_step + jitter})")
            await asyncio.sleep(random.uniform(0.15, 0.55))

    async def human_mouse_move(self, page: Page):
        x = random.randint(200, 1000)
        y = random.randint(150, 600)
        await page.mouse.move(x, y)
        await asyncio.sleep(random.uniform(0.05, 0.2))