import asyncio
import fcntl
import time
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from urllib.parse import urlsplit

from src.crawler.config import SiteConfig
from src.crawler.document import Document
from src.crawler.fetch import Access, BrowserFetcher, Fetched, HttpFetcher, Robots
from src.crawler.output import IndexWriter, PageWriter, StatusCsv, slug_for
from src.crawler.store import TERMINAL, HostState, Page, Status, Store
from src.crawler.urls import normalize, slash_twin


def summarize(counts: dict[str, int]) -> str:
    return " ".join(f"{status}={number}" for status, number in sorted(counts.items()))


class Outcome(StrEnum):
    OK = "ok"
    HUB = "hub"
    BLOCKED = "blocked"
    EMPTY = "empty"
    REFUSED = "refused"
    IP_BLOCKED = "ip_blocked"
    ERROR = "error"
    GONE = "gone"
    SKIPPED = "skipped"


@dataclass
class SavedPage:
    url: str | None
    html: bytes
    fetched_at: datetime


@dataclass
class Verdict:
    outcome: Outcome
    reason: str = ""


class Judge:
    def __init__(self, config: SiteConfig) -> None:
        self.block = config.block

    def __call__(self, fetched: Fetched, document: Document, has_links: bool) -> Verdict:
        if fetched.status is None:
            return Verdict(Outcome.ERROR, fetched.error)
        # Block pages rarely use the site's layout, so they are searched outside the content selector too.
        title = document.title.casefold()
        haystack = f"{title}\n{document.page_text.casefold()}"
        if phrase := self._find(self.block.ip_phrases, haystack):
            return Verdict(Outcome.IP_BLOCKED, f"HTTP {fetched.status}, ip phrase: {phrase}")
        if found := self._find(self.block.ip_titles, title):
            return Verdict(Outcome.IP_BLOCKED, f"HTTP {fetched.status}, ip title: {found}")
        if fetched.status in self.block.statuses:
            return Verdict(Outcome.BLOCKED, f"HTTP {fetched.status}")
        if fetched.status in (401, 403):
            return Verdict(Outcome.REFUSED, f"HTTP {fetched.status}")
        if fetched.status >= 500:
            return Verdict(Outcome.ERROR, f"HTTP {fetched.status}")
        if fetched.status >= 400:
            return Verdict(Outcome.GONE, f"HTTP {fetched.status}")
        if found := self._find(self.block.titles, title):
            return Verdict(Outcome.BLOCKED, f"block title: {found}")
        if phrase := self._find(self.block.phrases, haystack):
            return Verdict(Outcome.BLOCKED, f"block phrase: {phrase}")
        if self.block.empty_text and len(document.text) < self.block.min_text:
            if has_links:
                return Verdict(Outcome.HUB, "no text, links only")
            return Verdict(Outcome.EMPTY, "empty text")
        return Verdict(Outcome.OK)

    @staticmethod
    def _find(needles: list[str], haystack: str) -> str | None:
        return next((needle for needle in needles if needle.casefold() in haystack), None)


class Crawler:
    def __init__(
        self,
        config: SiteConfig,
        *,
        respect_robots: bool = True,
        requeue: list[Status] | None = None,
        echo: Callable[[str], None] = print,
    ) -> None:
        self.config = config
        self.echo = echo
        self.requeue = requeue or []
        self.store = Store(config.output_dir / "crawl.db")
        self.http = HttpFetcher(config)
        self.browser = BrowserFetcher(config, echo)
        self.robots = Robots(self.http, config.user_agent, self._pace, enabled=respect_robots)
        self.judge = Judge(config)
        self.writer = PageWriter(config.output_dir)
        self.status_csv = StatusCsv(config.output_dir / "status.csv")
        self.index = IndexWriter(config.output_dir / "INDEX.md", config.name)
        self.home_host = urlsplit(config.start_urls[0]).netloc
        self.last_request = 0.0
        self.blocked_hosts: set[str] = set()

    async def run(self) -> dict[str, int]:
        with self._lock():
            return await self._run()

    @contextmanager
    def _lock(self) -> Iterator[None]:
        self.config.output_dir.mkdir(parents=True, exist_ok=True)
        with (self.config.output_dir / "crawl.lock").open("w") as lock:
            # flock is dropped by the kernel when the process dies, so a killed run never leaves a stale lock.
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RuntimeError(f"another sitegrab run is using {self.config.output_dir}") from None
            yield

    async def _run(self) -> dict[str, int]:
        await self.store.open(self.config.limits.max_attempts)
        progress = asyncio.create_task(self._report_progress())
        try:
            for status in self.requeue:
                count = await self.store.requeue(status)
                self.echo(f"requeued {count} {status} pages")
            for url in self.config.start_urls:
                await self.store.add(self._normalize(url), 0)
            self.echo(f"status: {self.status_csv.path}")
            self.status_csv.rewrite(await self.store.pages(*TERMINAL))
            self.blocked_hosts = await self.store.ip_blocked_hosts()
            await self._loop()
            pages = await self.store.pages()
            self.status_csv.rewrite(pages)
            self.index.write(page for page in pages if page.status == Status.DONE)
            for host in sorted(self.blocked_hosts):
                left = sum(page.host == host and page.status == Status.PENDING for page in pages)
                self.echo(
                    f"{host}: IP blocked, {left} pages left; change route, rerun with --requeue ip_blocked"
                )
            return await self.store.counts()
        finally:
            progress.cancel()
            # A progress query cut off mid-read would keep a SQLite read lock past the engine's dispose.
            with suppress(asyncio.CancelledError):
                await progress
            await self.http.close()
            await self.browser.close()
            await self.store.close()

    async def import_saved(self, saved: Iterable[SavedPage]) -> Counter[str]:
        """Adopt pages saved by another tool as done, so the next crawl only fetches what is missing."""
        counts: Counter[str] = Counter()
        with self._lock():
            await self.store.open(self.config.limits.max_attempts)
            try:
                starts = {self._normalize(url) for url in self.config.start_urls}
                for item in saved:
                    counts[await self._adopt(item, starts)] += 1
                pages = await self.store.pages()
                self.status_csv.rewrite(pages)
                self.index.write(page for page in pages if page.status == Status.DONE)
            finally:
                await self.http.close()
                await self.store.close()
        return counts

    async def _adopt(self, item: SavedPage, starts: set[str]) -> str:
        if item.url is None:
            return "no_url"
        url = self._normalize(item.url)
        if url not in starts and not self.config.follows(url):
            return "outside_rules"
        page = await self.store.get(url)
        if page and page.status == Status.DONE:
            return "duplicate"
        if page is None:
            await self.store.add(url, 0 if url in starts else 1)
            page = await self.store.get(url)
            assert page
        fetched = Fetched(
            url=page.url, status=200, content=item.html, content_type="text/html; charset=utf-8"
        )
        document = self._document(fetched)
        verdict = self.judge(fetched, document, has_links=self._hub_links(document))
        if verdict.outcome not in (Outcome.OK, Outcome.HUB):
            page.reason = f"import rejected: {verdict.reason}"
            await self.store.save(page)
            return "rejected"
        await self._accept(page, fetched, document, "imported", fetched_at=item.fetched_at)
        return "done"

    async def _report_progress(self) -> None:
        while True:
            await asyncio.sleep(self.config.limits.progress_every)
            self.echo(f"progress: {summarize(await self.store.counts())}")

    async def _loop(self) -> None:
        while True:
            now = time.time()
            paused = await self.store.paused_hosts(now)
            page = await self.store.next_due(now, self.blocked_hosts | set(paused))
            if page is None:
                retries = await self.store.earliest_retry_by_host(self.blocked_hosts)
                if not retries:
                    return
                wake = min(max(at, paused.get(host, 0.0)) for host, at in retries.items())
                await asyncio.sleep(max(wake - now, 0.0))
                continue
            try:
                outcome = await self._crawl(page)
            except Exception as error:
                crash = f"{type(error).__name__}: {error}"[:300]
                self.echo(f"crashed on {page.url}: {crash}")
                # The in-memory page may hold the value that broke the save; retry from the stored row.
                stored = await self.store.get(page.url) or page
                await self._retry(stored, Verdict(Outcome.ERROR, f"crash: {crash}"))
                continue
            if outcome is Outcome.IP_BLOCKED:
                self.blocked_hosts.add(page.host)
                self.echo(f"{page.host}: IP blocked at {page.url}; skipping this host, other hosts go on")

    async def _crawl(self, page: Page) -> Outcome:
        page.status = Status.IN_PROGRESS
        await self.store.save(page)
        access, reason = await self.robots.access(page.url)
        if access is Access.UNREACHABLE:
            await self._retry(page, Verdict(Outcome.ERROR, reason))
            return Outcome.ERROR
        if access is not Access.ALLOWED:
            await self._finish(page, Status.REFUSED if access is Access.REFUSED else Status.SKIPPED, reason)
            return Outcome.SKIPPED
        host = await self.store.host(page.host)
        # A host that just answered with empty or block pages is likely overloaded; a browser visit adds load.
        fetched, document = await self._fetch(page.url, browser_allowed=host.streak == 0)
        final = self._normalize(fetched.url)
        if final not in (page.url, slash_twin(page.url)) and not self.config.follows(final):
            await self._finish(page, Status.SKIPPED, f"redirected outside follow rules to {final}")
            return Outcome.SKIPPED
        if fetched.status == 200 and not fetched.is_html:
            await self._finish(page, Status.SKIPPED, f"not HTML: {fetched.media_type}")
            return Outcome.SKIPPED
        verdict = self.judge(fetched, document, has_links=self._hub_links(document))
        match verdict.outcome:
            case Outcome.OK | Outcome.HUB:
                await self._accept(page, fetched, document, verdict.reason)
                host.streak = 0
                await self.store.save_host(host)
            case Outcome.GONE:
                await self._finish(page, Status.FAILED, verdict.reason)
            case Outcome.IP_BLOCKED:
                await self._finish(page, Status.IP_BLOCKED, verdict.reason)
            case Outcome.REFUSED:
                await self._finish(page, Status.REFUSED, verdict.reason)
                await self._strike(host, None)
            case Outcome.BLOCKED:
                await self._retry(page, verdict)
                await self._strike(host, document.page_hash)
            case Outcome.EMPTY:
                await self._retry(page, verdict)
                await self._strike(host, None)
            case Outcome.ERROR:
                await self._retry(page, verdict)
        return verdict.outcome

    async def _fetch(self, url: str, browser_allowed: bool) -> tuple[Fetched, Document]:
        await self._pace()
        if self.config.browser == "always":
            fetched = await self.browser.fetch(url)
        else:
            fetched = await self.http.fetch(url)
        document = self._document(fetched)
        if (
            self.config.browser == "auto"
            and browser_allowed
            and fetched.status == 200
            and fetched.is_html
            and not document.text
        ):
            await self._pace()
            rendered = await self.browser.fetch(url)
            if rendered.status is not None:
                fetched, document = rendered, self._document(rendered)
        return fetched, document

    async def _pace(self) -> None:
        wait = self.last_request + self.config.limits.delay - time.time()
        if wait > 0:
            await asyncio.sleep(wait)
        self.last_request = time.time()

    async def _strike(self, host: HostState, block_hash: str | None) -> None:
        host.streak += 1
        repeated = block_hash is not None and block_hash == host.last_block_hash
        host.last_block_hash = block_hash or host.last_block_hash
        if repeated or host.streak >= self.config.block.pause_after:
            cooldown = self.config.limits.cooldown
            why = "same block page again" if repeated else f"{host.streak} bad pages in a row"
            host.cooldown_until, host.streak = time.time() + cooldown, 0
            self.echo(f"{host.host}: {why}; pausing this host {cooldown:g}s")
        await self.store.save_host(host)

    async def _accept(
        self, page: Page, fetched: Fetched, document: Document, note: str, fetched_at: datetime | None = None
    ) -> None:
        final = self._normalize(fetched.url)
        known = None if final in (page.url, slash_twin(page.url)) else await self.store.get(final)
        if known and known.status == Status.DONE and known.slug:
            await self._finish(page, Status.DONE, f"same page as {known.url}")
            return
        page.title = document.title
        page.content_hash = document.text_hash
        page.topic = self.config.topic_for(page.url, document.title, document.text)
        page.fetched_at = fetched_at or datetime.now()
        page.slug = slug_for(page.url, self.home_host)
        self.writer.write(page, document)
        # Links go in before the page is done: a kill in between refetches the page instead of losing them.
        if page.depth < self.config.max_depth:
            room = self.config.max_pages - await self.store.count()
            for link in self._followable(document.links):
                if room <= 0:
                    break
                if await self.store.add(link, page.depth + 1):
                    room -= 1
        if final not in (page.url, slash_twin(page.url)):
            alias = known or Page(url=final, host=urlsplit(final).netloc, depth=page.depth)
            alias.status, alias.reason, alias.slug = Status.DONE, f"same page as {page.url}", None
            await self.store.save(alias)
            note = note or f"redirected to {final}"
        await self._finish(page, Status.DONE, note)

    def _followable(self, links: list[str]) -> list[str]:
        return [link for link in map(self._normalize, links) if self.config.follows(link)]

    def _hub_links(self, document: Document) -> bool:
        links = document.content_links if self.config.block.hub == "content" else document.links
        return bool(self._followable(links))

    def _document(self, fetched: Fetched) -> Document:
        return Document(fetched.url, fetched.content, self.config.content, fetched.charset)

    def _normalize(self, url: str) -> str:
        return normalize(url, self.config.query_params)

    async def _retry(self, page: Page, verdict: Verdict) -> None:
        limits = self.config.limits
        page.attempts += 1
        if page.attempts >= limits.max_attempts:
            await self._finish(page, Status.FAILED, f"{verdict.reason} after {page.attempts} attempts")
            return
        page.status = Status.PENDING
        page.reason = verdict.reason
        page.next_attempt_at = time.time() + limits.backoff * 2 ** (page.attempts - 1)
        await self.store.save(page)

    async def _finish(self, page: Page, status: Status, reason: str) -> None:
        page.status = status
        page.reason = reason
        await self.store.save(page)
        self.status_csv.append(page)
