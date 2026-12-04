import re
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass
from enum import StrEnum
from typing import Any
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx
from playwright.async_api import TimeoutError as PlaywrightTimeout
from playwright.async_api import async_playwright

from src.crawler.config import SiteConfig

HTML_TYPES = ("text/html", "application/xhtml+xml")


@dataclass
class Fetched:
    url: str
    status: int | None
    content: bytes = b""
    content_type: str = ""
    error: str = ""

    @property
    def media_type(self) -> str:
        return self.content_type.split(";", 1)[0].strip().lower()

    @property
    def is_html(self) -> bool:
        return self.media_type in ("", *HTML_TYPES)

    @property
    def charset(self) -> str | None:
        match = re.search(r"charset=[\"']?([\w.:-]+)", self.content_type, re.IGNORECASE)
        return match.group(1) if match else None

    @property
    def text(self) -> str:
        return self.content.decode(self.charset or "utf-8", errors="replace")


class HttpFetcher:
    def __init__(self, config: SiteConfig) -> None:
        self.client = httpx.AsyncClient(
            follow_redirects=True,
            timeout=config.limits.timeout,
            headers={"User-Agent": config.user_agent},
            proxy=config.proxy,
        )

    async def fetch(self, url: str, html_only: bool = True) -> Fetched:
        try:
            async with self.client.stream("GET", url) as response:
                fetched = Fetched(
                    url=str(response.url),
                    status=response.status_code,
                    content_type=response.headers.get("content-type", ""),
                )
                # A link to a large file should not download it just to find out it is not a page.
                if fetched.is_html or not html_only:
                    fetched.content = await response.aread()
                return fetched
        except httpx.HTTPError as error:
            return Fetched(url=url, status=None, error=f"{type(error).__name__}: {error}".rstrip(": "))

    async def close(self) -> None:
        await self.client.aclose()


class BrowserFetcher:
    def __init__(self, config: SiteConfig, echo: Callable[[str], None] = print) -> None:
        self.config = config
        self.echo = echo
        self.playwright: Any = None
        self.browser: Any = None
        self.unavailable = False

    async def fetch(self, url: str) -> Fetched:
        if self.unavailable:
            return Fetched(url=url, status=None, error="browser unavailable")
        context = None
        try:
            if self.browser is None:
                await self._start()
            context = await self.browser.new_context(user_agent=self.config.user_agent)
            page = await context.new_page()
            response = await page.goto(
                url, wait_until="domcontentloaded", timeout=self.config.limits.timeout * 1000
            )
            # Chat and analytics widgets can keep the network busy forever: wait for idle only briefly.
            with suppress(PlaywrightTimeout):
                await page.wait_for_load_state("networkidle", timeout=self.config.limits.render_wait * 1000)
            return Fetched(
                url=page.url,
                status=response.status if response else None,
                content=(await page.content()).encode(),
                content_type="text/html; charset=utf-8",
            )
        except Exception as error:
            return Fetched(url=url, status=None, error=f"browser: {type(error).__name__}: {error}")
        finally:
            if context is not None:
                await context.close()

    async def _start(self) -> None:
        try:
            await self._launch()
        except Exception as error:
            self.unavailable = True
            self.echo(f"browser unavailable, fallback off: {type(error).__name__}: {error}")
            raise

    async def _launch(self) -> None:
        self.playwright = await async_playwright().start()
        # Chromium has no socks5h scheme; its socks5 already resolves names through the proxy.
        server = self.config.proxy.replace("socks5h://", "socks5://") if self.config.proxy else None
        proxy = {"server": server} if server else None
        # The installed Chrome avoids a separate `playwright install chromium` download.
        self.browser = await self.playwright.chromium.launch(channel="chrome", headless=True, proxy=proxy)

    async def close(self) -> None:
        if self.browser is not None:
            await self.browser.close()
        if self.playwright is not None:
            await self.playwright.stop()


class Access(StrEnum):
    ALLOWED = "allowed"
    DISALLOWED = "disallowed"
    UNREACHABLE = "unreachable"
    REFUSED = "refused"


class Robots:
    def __init__(
        self,
        fetcher: HttpFetcher,
        user_agent: str,
        pace: Callable[[], Awaitable[None]],
        enabled: bool = True,
    ) -> None:
        self.fetcher = fetcher
        self.pace = pace
        self.user_agent = user_agent
        self.enabled = enabled
        self.rules: dict[str, RobotFileParser | int] = {}

    async def access(self, url: str) -> tuple[Access, str]:
        if not self.enabled:
            return Access.ALLOWED, ""
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self.rules:
            await self.pace()
            fetched = await self.fetcher.fetch(f"{origin}/robots.txt", html_only=False)
            # RFC 9309 2.3.1.4: unreachable robots.txt means complete disallow, so the page waits and retries.
            if fetched.status is None or fetched.status >= 500:
                return Access.UNREACHABLE, "robots.txt unreachable"
            self.rules[origin] = self._parse(fetched)
        rules = self.rules[origin]
        # 401/403 on robots.txt is the server refusing us, not the site opting out (RFC 9309 2.3.1.3).
        if isinstance(rules, int):
            return Access.REFUSED, f"robots.txt answered HTTP {rules}"
        if rules.can_fetch(self.user_agent, url):
            return Access.ALLOWED, ""
        return Access.DISALLOWED, "disallowed by robots.txt"

    # RobotFileParser.read() would fetch on its own, bypassing the configured proxy.
    @staticmethod
    def _parse(fetched: Fetched) -> RobotFileParser | int:
        assert fetched.status is not None
        if fetched.status in (401, 403):
            return fetched.status
        parser = RobotFileParser()
        parser.parse(fetched.text.splitlines() if fetched.status == 200 else [])
        return parser
