import asyncio
import time

from src.cli import app
from src.crawler.config import Block, Content
from src.crawler.crawler import Crawler
from src.crawler.fetch import BrowserFetcher, Fetched
from src.crawler.store import HostState, Status, Store
from typer.testing import CliRunner

from tests.local_site import FAST, LocalSite, make_config, page
from tests.test_crawler import crawl, pages

CAPTCHA = page("Captcha", "Доступ ограничен")
EMPTY_BODY = "<html><body></body></html>"


def hit_time(site: LocalSite, path: str, nth: int = 0) -> float:
    return [moment for hit, moment in site.hit_times if hit == path][nth]


def describe_hosts():
    def it_keeps_crawling_other_hosts_after_one_blocks_our_ip(tmp_path):
        with LocalSite() as a, LocalSite() as b:
            a.pages["/"] = page("A", "a home", [b.url + "/1", "/x", b.url + "/2", "/y"])
            a.pages["/x"], a.pages["/y"] = page("X", "x text"), page("Y", "y text")
            b.pages["/1"] = b.pages["/2"] = page("Forbidden", "Ваш IP заблокирован")
            config = make_config(a, tmp_path, follow={a.host: ["^/"], b.host: ["^/"]})
            crawl(config)
            result = {item.url: item.status for item in pages(config).values()}
            assert result[a.url + "/x"] == result[a.url + "/y"] == Status.DONE
            assert sorted(result[b.url + path] for path in ("/1", "/2")) == [
                Status.IP_BLOCKED,
                Status.PENDING,
            ]

            crawl(config)
            assert b.hits["/1"] + b.hits["/2"] == 1

    def it_finds_block_phrases_outside_the_content_selector(site, tmp_path):
        site.pages["/start"] = page("Start", "hello", ["/ipb"])
        site.pages["/ipb"] = (
            "<html><head><title>Ошибка</title></head><body><div>Ваш IP заблокирован</div></body></html>"
        )
        config = make_config(site, tmp_path, start="/start", content=Content(selector="article"))
        crawl(config)
        assert pages(config)["/ipb"].status == Status.IP_BLOCKED

    def it_marks_a_bare_403_refused_and_can_requeue_it(site, tmp_path):
        site.pages["/start"] = page("Start", "hello", ["/forbid"])
        original = site.respond
        site.respond = lambda path, hit: (  # type: ignore[method-assign]
            (403, "text/html", "<html><body>Forbidden</body></html>")
            if path == "/forbid"
            else original(path, hit)
        )
        config = make_config(site, tmp_path, start="/start")
        crawl(config)
        assert pages(config)["/forbid"].status == Status.REFUSED
        crawl(config, requeue=[Status.REFUSED])
        assert site.hits["/forbid"] == 2

    def it_marks_pages_refused_when_robots_txt_answers_403(site, tmp_path):
        original = site.respond
        site.respond = lambda path, hit: (  # type: ignore[method-assign]
            (403, "text/plain", "no") if path == "/robots.txt" else original(path, hit)
        )
        config = make_config(site, tmp_path, start="/a")
        crawl(config)
        result = pages(config)["/a"]
        assert (result.status, result.reason) == (Status.REFUSED, "robots.txt answered HTTP 403")
        assert site.hits["/a"] == 0

    def it_exits_non_zero_when_a_host_blocked_us(site, tmp_path):
        site.pages["/start"] = page("Start", "hello", ["/ip"])
        site_file = tmp_path / "local.toml"
        site_file.write_text(
            f'name = "local"\nstart_urls = ["{site.url}/start"]\nbrowser = "never"\n'
            '[limits]\ndelay = 0.0\n[block]\nip_phrases = ["IP заблокирован"]\n'
        )
        result = CliRunner().invoke(app, ["crawl", str(site_file), "--data-dir", str(tmp_path)])
        assert result.exit_code == 1
        assert f"{site.host}: IP blocked" in result.stdout


def describe_pauses():
    def it_retries_an_empty_page_without_pausing_the_host(site, tmp_path):
        site.pages["/start"] = page("Start", "hello", ["/empty", "/a"])
        config = make_config(
            site, tmp_path, start="/start", max_depth=1, limits=FAST.model_copy(update={"cooldown": 5})
        )
        started = time.time()
        crawl(config)
        assert time.time() - started < 3
        assert pages(config)["/empty"].status == Status.FAILED
        assert hit_time(site, "/a") < hit_time(site, "/empty", 1)

    def it_pauses_the_host_after_several_empty_pages_in_a_row(site, tmp_path):
        links = ["/e1", "/e2", "/e3", "/a"]
        site.pages["/start"] = page("Start", "hello", links)
        for path in links[:3]:
            site.pages[path] = f"<html><head><title>{path}</title></head><body></body></html>"
        config = make_config(site, tmp_path, start="/start", max_depth=1, block=Block(pause_after=3))
        crawl(config)
        assert hit_time(site, "/a") - hit_time(site, "/e3") >= FAST.cooldown

    def it_pauses_when_the_same_block_page_repeats(site, tmp_path):
        site.pages["/start"] = page("Start", "hello", ["/cap1", "/cap2", "/a"])
        site.pages["/cap1"] = site.pages["/cap2"] = CAPTCHA
        config = make_config(site, tmp_path, start="/start", max_depth=1)
        crawl(config)
        assert hit_time(site, "/a") - hit_time(site, "/cap2") >= FAST.cooldown
        assert hit_time(site, "/cap2") - hit_time(site, "/cap1") < FAST.cooldown

    def it_keeps_the_pause_across_a_restart(site, tmp_path):
        config = make_config(site, tmp_path, start="/a")

        async def pause_host() -> None:
            store = Store(config.output_dir / "crawl.db")
            await store.open(max_attempts=3)
            await store.save_host(HostState(host=site.host, cooldown_until=time.time() + 0.5))
            await store.close()

        asyncio.run(pause_host())
        started = time.time()
        crawl(config)
        assert hit_time(site, "/a") - started >= 0.45

    def it_queues_links_of_a_hub_page_with_no_text(site, tmp_path):
        site.pages["/start"] = page("Start", "hello", ["/hub"])
        site.pages["/hub"] = (
            "<html><head><title>Hub</title></head><body><ul><li><a href='/a'>A</a></li></ul></body></html>"
        )
        config = make_config(site, tmp_path, start="/start", content=Content(selector="article"))
        crawl(config)
        result = pages(config)
        assert result["/hub"].status == Status.DONE
        assert result["/a"].status == Status.DONE
        assert site.hits["/hub"] == 1

    def it_skips_the_browser_while_the_host_looks_overloaded(site, tmp_path, monkeypatch):
        calls: list[str] = []

        async def fake_browser(self, url):
            calls.append(url)
            return Fetched(
                url=url, status=200, content=b"<html><body></body></html>", content_type="text/html"
            )

        monkeypatch.setattr(BrowserFetcher, "fetch", fake_browser)
        site.pages["/start"] = page("Start", "hello", ["/e1", "/e2"])
        site.pages["/e1"] = site.pages["/e2"] = EMPTY_BODY
        limits = FAST.model_copy(update={"max_attempts": 2})
        config = make_config(
            site, tmp_path, start="/start", browser="auto", limits=limits, block=Block(pause_after=10)
        )
        asyncio.run(Crawler(config, echo=lambda _line: None).run())
        assert site.hits["/e1"] + site.hits["/e2"] == 4
        assert len(calls) == 1
