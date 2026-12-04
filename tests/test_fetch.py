from src.crawler.fetch import HttpFetcher
from src.crawler.store import Status

from tests.local_site import make_config, page
from tests.test_crawler import crawl, pages

CP1251_TITLE = "Помощь"


def describe_responses():
    def it_reads_links_after_an_xml_declaration(site, tmp_path):
        site.raw["/start"] = (
            "application/xhtml+xml",
            b'<?xml version="1.0" encoding="utf-8"?>\n<html><head><title>X</title></head>'
            b'<body><p>hello text</p><a href="/a">a</a></body></html>',
        )
        config = make_config(site, tmp_path, start="/start", max_depth=1)
        crawl(config)
        assert pages(config)["/a"].status == Status.DONE

    def it_honours_the_meta_charset(site, tmp_path):
        body = f'<html><head><meta charset="windows-1251"><title>{CP1251_TITLE}</title></head>'
        site.raw["/start"] = (
            "text/html",
            (body + "<body><p>Текст страницы</p></body></html>").encode("cp1251"),
        )
        config = make_config(site, tmp_path, start="/start")
        crawl(config)
        assert pages(config)["/start"].title == CP1251_TITLE

    def it_prefers_the_header_charset(site, tmp_path):
        body = f"<html><head><title>{CP1251_TITLE}</title></head><body><p>Текст</p></body></html>"
        site.raw["/start"] = ("text/html; charset=windows-1251", body.encode("cp1251"))
        config = make_config(site, tmp_path, start="/start")
        crawl(config)
        assert pages(config)["/start"].title == CP1251_TITLE

    def it_skips_files_that_are_not_html(site, tmp_path):
        site.raw["/shot.png"] = ("image/png", b"\x89PNG\r\n\x1a\n\x00\x00binary")
        site.pages["/start"] = page("Start", "hello", ["/shot.png"])
        config = make_config(site, tmp_path, start="/start", max_depth=1)
        crawl(config)
        shot = pages(config)["/shot.png"]
        assert (shot.status, shot.reason) == (Status.SKIPPED, "not HTML: image/png")
        assert len(list((tmp_path / "local" / "pages").glob("*.md"))) == 1


def describe_socks_proxy():
    def it_builds_a_client_for_a_socks_proxy(site, tmp_path):
        HttpFetcher(make_config(site, tmp_path, proxy="socks5://127.0.0.1:1080"))
