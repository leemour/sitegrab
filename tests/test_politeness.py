import asyncio
import fcntl

import pytest
from src.crawler.config import SiteConfig
from src.crawler.crawler import Crawler, Judge, Outcome
from src.crawler.document import Document
from src.crawler.fetch import Fetched
from src.crawler.store import Status

from tests.local_site import FAST, make_config
from tests.test_crawler import crawl, pages


def times(site, path):
    return [moment for hit, moment in site.hit_times if hit == path]


def describe_politeness():
    def it_paces_the_robots_txt_request_too(site, tmp_path):
        config = make_config(
            site, tmp_path, start="/a", max_depth=0, limits=FAST.model_copy(update={"delay": 0.3})
        )
        crawl(config)
        assert times(site, "/a")[0] - times(site, "/robots.txt")[0] >= 0.29

    def it_keeps_requests_apart_by_the_delay(site, tmp_path):
        config = make_config(site, tmp_path, start="/a", limits=FAST.model_copy(update={"delay": 0.2}))
        crawl(config)
        moments = sorted(moment for _path, moment in site.hit_times)
        assert len(moments) == 3
        assert all(later - earlier >= 0.19 for earlier, later in zip(moments, moments[1:], strict=False))

    def it_refuses_to_run_twice_on_one_site(site, tmp_path):
        config = make_config(site, tmp_path, start="/a")
        config.output_dir.mkdir(parents=True)
        with (config.output_dir / "crawl.lock").open("w") as held:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with pytest.raises(RuntimeError, match="another sitegrab run"):
                asyncio.run(Crawler(config, echo=lambda _line: None).run())
        assert site.hits["/a"] == 0

    def it_renders_a_page_whose_network_never_goes_idle(site, tmp_path):
        config = make_config(site, tmp_path, start="/js-busy", browser="auto")
        crawl(config)
        assert pages(config)["/js-busy"].status == Status.DONE


def describe_retries():
    def it_doubles_the_wait_after_each_failure(site, tmp_path):
        config = make_config(site, tmp_path, start="/error", limits=FAST.model_copy(update={"backoff": 0.1}))
        crawl(config)
        first, second, third = times(site, "/error")
        assert second - first >= 0.1
        assert third - second >= 0.2
        assert third - second > second - first

    @pytest.mark.parametrize("status", [429, 503])
    def it_treats_rate_limit_answers_as_blocks_not_errors(status):
        config = SiteConfig(name="x", start_urls=["https://x.test/"])
        fetched = Fetched(
            url="https://x.test/", status=status, content=b"<p>slow down</p>", content_type="text/html"
        )
        verdict = Judge(config)(
            fetched, Document(fetched.url, fetched.content, config.content), has_links=False
        )
        assert verdict.outcome is Outcome.BLOCKED

    def it_marks_pages_refused_when_robots_txt_answers_401(site, tmp_path):
        original = site.respond
        site.respond = lambda path, hit: (  # type: ignore[method-assign]
            (401, "text/plain", "no") if path == "/robots.txt" else original(path, hit)
        )
        config = make_config(site, tmp_path, start="/a")
        crawl(config)
        assert pages(config)["/a"].reason == "robots.txt answered HTTP 401"
