import asyncio

from src.crawler.crawler import Crawler
from src.crawler.fetch import BrowserFetcher
from src.crawler.output import PageWriter
from src.crawler.store import Page, Status, Store

from tests.local_site import make_config, page
from tests.test_crawler import crawl, pages


def describe_a_page_that_crashes():
    def it_fails_that_page_and_crawls_the_rest(site, tmp_path, monkeypatch):
        site.pages["/start"] = page("Start", "hello", ["/poison", "/a"])
        site.pages["/poison"] = page("Poison", "poison text")
        original = PageWriter.write

        def write(self, item, document):
            if item.url.endswith("/poison"):
                raise OSError("disk says no")
            return original(self, item, document)

        monkeypatch.setattr(PageWriter, "write", write)
        config = make_config(site, tmp_path, start="/start", max_depth=1)
        crawl(config)
        result = pages(config)
        assert result["/a"].status == Status.DONE
        assert result["/poison"].status == Status.FAILED
        assert "OSError: disk says no" in result["/poison"].reason
        assert site.hits["/poison"] == 3

    def it_counts_an_interrupted_attempt(tmp_path):
        async def scenario() -> list[Page]:
            store = Store(tmp_path / "crawl.db")
            await store.open(max_attempts=3)
            await store.add("http://x.test/a", 0)
            await store.add("http://x.test/b", 0)
            for url, attempts in (("http://x.test/a", 2), ("http://x.test/b", 0)):
                item = await store.get(url)
                assert item
                item.status, item.attempts = Status.IN_PROGRESS, attempts
                await store.save(item)
            await store.close()
            store = Store(tmp_path / "crawl.db")
            await store.open(max_attempts=3)
            try:
                return await store.pages()
            finally:
                await store.close()

        a, b = asyncio.run(scenario())
        assert (a.status, a.attempts) == (Status.FAILED, 3)
        assert a.reason == "interrupted 3 times"
        assert (b.status, b.attempts) == (Status.PENDING, 1)


def describe_a_missing_browser():
    def it_warns_once_and_keeps_crawling(site, tmp_path, monkeypatch):
        async def no_chrome(self):
            raise RuntimeError("Executable doesn't exist")

        monkeypatch.setattr(BrowserFetcher, "_launch", no_chrome)
        site.pages["/start"] = page("Start", "hello", ["/js", "/empty", "/a"])
        config = make_config(site, tmp_path, start="/start", browser="auto", max_depth=1)
        lines: list[str] = []
        asyncio.run(Crawler(config, echo=lines.append).run())
        result = pages(config)
        assert result["/a"].status == Status.DONE
        assert result["/js"].status == Status.FAILED
        assert sum("browser unavailable" in line for line in lines) == 1


def describe_a_page_that_breaks_the_database_save():
    def it_retries_from_the_stored_row_instead_of_crashing_the_run(site, tmp_path, monkeypatch):
        monkeypatch.setattr("src.crawler.crawler.slug_for", lambda url, host: "same")
        site.pages["/start"] = page("Start", "hello", ["/a"])
        config = make_config(site, tmp_path, start="/start", max_depth=1)
        crawl(config)
        result = pages(config)
        assert result["/start"].status == Status.DONE
        assert result["/a"].status == Status.FAILED
        assert "IntegrityError" in result["/a"].reason
