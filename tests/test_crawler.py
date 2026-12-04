import asyncio
import os
import signal
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest
from src.crawler.config import SiteConfig
from src.crawler.crawler import Crawler
from src.crawler.store import Page, Status, Store

from tests.local_site import FAST, make_config


class Killed(BaseException):
    """Stands in for SIGKILL: BaseException gets past the crawler's per-page error handling."""


def crawl(config: SiteConfig, **options) -> dict[str, int]:
    return asyncio.run(Crawler(config, echo=lambda _line: None, **options).run())


def pages(config: SiteConfig) -> dict[str, Page]:
    async def load() -> list[Page]:
        store = Store(config.output_dir / "crawl.db")
        try:
            return await store.pages()
        finally:
            await store.close()

    return {
        page.url.removeprefix(config.start_urls[0].rsplit("/", 1)[0]): page for page in asyncio.run(load())
    }


def describe_crawl():
    def it_records_each_outcome(site, tmp_path):
        config = make_config(site, tmp_path)
        crawl(config)
        result = pages(config)

        assert {path: page.status for path, page in result.items()} == {
            "/": Status.DONE,
            "/a": Status.DONE,
            "/a/child": Status.DONE,
            "/empty": Status.FAILED,
            "/error": Status.FAILED,
            "/flaky": Status.DONE,
            "/gone": Status.FAILED,
            "/private": Status.SKIPPED,
            "/slow": Status.DONE,
            "/external": Status.FAILED,
        }
        assert result["/empty"].reason == "empty text after 3 attempts"
        assert result["/error"].reason == "HTTP 500 after 3 attempts"
        assert result["/gone"].reason == "HTTP 404"
        assert result["/private"].reason == "disallowed by robots.txt"
        assert result["/a"].title == "Page A"
        assert site.hits["/flaky"] == 2
        assert site.hits["/error"] == 3
        assert site.hits["/private"] == 0

    def it_ignores_robots_when_told(site, tmp_path):
        config = make_config(site, tmp_path, max_depth=1)
        crawl(config, respect_robots=False)
        assert pages(config)["/private"].reason == "HTTP 404"

    def it_treats_unreachable_robots_as_disallow_until_it_loads(site, tmp_path):
        site.robots_failures = 1
        config = make_config(site, tmp_path, max_depth=1)
        crawl(config)
        result = pages(config)
        assert site.hits["/robots.txt"] == 2
        assert site.hits["/"] == 1
        assert result["/"].attempts == 1
        assert result["/private"].reason == "disallowed by robots.txt"
        assert site.hits["/private"] == 0

    def it_keeps_links_when_killed_while_queueing_them(site, tmp_path, monkeypatch):
        config = make_config(site, tmp_path, max_depth=1)
        original_add = Store.add
        calls = 0

        async def failing_add(self, url, depth):
            nonlocal calls
            calls += 1
            if calls == 3:
                raise Killed
            return await original_add(self, url, depth)

        monkeypatch.setattr(Store, "add", failing_add)
        with pytest.raises(Killed):
            crawl(config)
        monkeypatch.setattr(Store, "add", original_add)
        crawl(config)

        assert site.hits["/"] == 2
        children = {"/a", "/empty", "/error", "/flaky", "/gone", "/private", "/slow", "/external"}
        assert children <= set(pages(config))

    def it_retries_a_page_that_times_out(site, tmp_path):
        config = make_config(
            site, tmp_path, start="/too-slow", limits=FAST.model_copy(update={"timeout": 0.3})
        )
        crawl(config)
        page = pages(config)["/too-slow"]
        assert page.status == Status.FAILED
        assert page.reason.startswith("ReadTimeout")
        assert site.hits["/too-slow"] == 3

    def it_stops_on_an_ip_block_without_retrying(site, tmp_path):
        site.pages["/start"] = "<html><body><p>start</p><a href='/ip'>ip</a><a href='/a'>a</a></body></html>"
        config = make_config(site, tmp_path, start="/start")
        crawl(config)
        result = pages(config)
        assert result["/ip"].status == Status.IP_BLOCKED
        assert result["/a"].status == Status.PENDING
        assert site.hits["/ip"] == 1

        crawl(config)
        assert site.hits["/ip"] == 1

        crawl(config, requeue=[Status.IP_BLOCKED])
        assert site.hits["/ip"] == 2

    def it_respects_max_depth_and_max_pages(site, tmp_path):
        config = make_config(site, tmp_path, max_depth=0)
        crawl(config)
        assert list(pages(config)) == ["/"]

        capped = make_config(site, tmp_path / "capped", max_pages=3)
        crawl(capped)
        assert len(pages(capped)) == 3

    def it_follows_only_matching_paths(site, tmp_path):
        host = site.url.removeprefix("http://")
        config = make_config(site, tmp_path, follow={host: ["^/a"]}, exclude=["child"])
        crawl(config)
        assert sorted(pages(config)) == ["/", "/a"]

    def it_renders_script_pages_in_the_browser(site, tmp_path):
        config = make_config(site, tmp_path, start="/js", browser="auto")
        crawl(config)
        assert pages(config)["/js"].status == Status.DONE


def describe_resume():
    def it_continues_after_the_process_is_killed(site, tmp_path):
        site_file = tmp_path / "local.toml"
        site_file.write_text(
            f'name = "local"\nstart_urls = ["{site.url}/slow-index"]\ndata_dir = "{tmp_path}"\n'
            'browser = "never"\n[limits]\ndelay = 0.0\n'
        )
        root = Path(__file__).parent.parent
        process = subprocess.Popen(
            [sys.executable, "-m", "src.cli", "crawl", str(site_file)],
            cwd=root,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        database = tmp_path / "local" / "crawl.db"
        deadline = time.time() + 20
        while time.time() < deadline and done_count(database) < 4:
            time.sleep(0.05)
        os.kill(process.pid, signal.SIGKILL)
        process.wait()
        killed_at = done_count(database)
        assert 4 <= killed_at < 13

        config = SiteConfig.load(site_file)
        crawl(config)

        statuses = {page.status for page in pages(config).values()}
        assert statuses == {Status.DONE}
        assert len(pages(config)) == 13
        refetched = [path for path, hits in site.hits.items() if path.startswith("/slow") and hits > 1]
        assert len(refetched) <= 1


def done_count(database: Path) -> int:
    if not database.exists():
        return 0
    try:
        with sqlite3.connect(database) as connection:
            return connection.execute("select count(*) from page where status = 'DONE'").fetchone()[0]
    except sqlite3.OperationalError:
        return 0
