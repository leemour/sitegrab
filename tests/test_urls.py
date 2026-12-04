from src.crawler.output import slug_for
from src.crawler.store import Status
from src.crawler.urls import normalize

from tests.local_site import make_config, page
from tests.test_crawler import crawl, pages


def describe_normalize():
    def it_lowercases_scheme_and_host_and_drops_default_port_and_fragment():
        assert normalize("HTTPS://Help.Example.COM:443/A/b#top") == "https://help.example.com/A/b"
        assert normalize("http://x.org:8080") == "http://x.org:8080/"

    def it_settles_percent_encoding():
        assert normalize("https://x.org/помощь") == normalize(
            "https://x.org/%D0%BF%D0%BE%D0%BC%D0%BE%D1%89%D1%8C"
        )
        assert normalize("https://x.org/a%7eb") == "https://x.org/a~b"

    def it_sorts_the_query_and_keeps_only_listed_params():
        assert normalize("https://x.org/a?b=2&a=1") == "https://x.org/a?a=1&b=2"
        assert normalize("https://x.org/a?page=2&utm_source=x", ["page"]) == "https://x.org/a?page=2"
        assert normalize("https://x.org/a?utm_source=x", []) == "https://x.org/a"


def describe_slug_for():
    def it_is_readable_ascii_with_a_url_hash():
        slug = slug_for("https://x.org/помощь/оплата", "x.org")
        assert slug.startswith("pomosch-oplata-")
        assert len(slug.rsplit("-", 1)[1]) == 8

    def it_keeps_similar_paths_apart():
        urls = [
            "https://x.org/a/b",
            "https://x.org/a-b",
            "https://x.org/x/",
            "https://x.org/x",
            "https://x.org/",
        ]
        assert len({slug_for(url, "x.org") for url in urls}) == 5

    def it_stays_short_for_long_paths():
        assert len(slug_for("https://x.org/" + "x" * 500, "x.org")) <= 89

    def it_names_other_hosts():
        assert slug_for("https://y.org/a", "x.org").startswith("y-org-a-")


def describe_crawl_urls():
    def it_saves_paths_that_used_to_collide(site, tmp_path):
        links = ["/a/b", "/a-b", "/" + "x" * 300, "/%D0%BF%D0%BE%D0%BC%D0%BE%D1%89%D1%8C"]
        site.pages["/start"] = page("Start", "hello", links)
        for link in links:
            site.pages[link] = page("T" + link[:20], "text of " + link[:20])
        config = make_config(site, tmp_path, start="/start", max_depth=1)
        crawl(config)
        assert {item.status for item in pages(config).values()} == {Status.DONE}
        assert len(list((tmp_path / "local" / "pages").glob("*.md"))) == 5

    def it_treats_a_trailing_slash_as_the_same_page(site, tmp_path):
        site.pages["/start"] = page("Start", "hello", ["/a", "/a/", "/A#x"])
        config = make_config(site, tmp_path, start="/start", max_depth=1, follow={site.host: ["^/[aA]"]})
        crawl(config)
        assert sorted(pages(config)) == ["/A", "/a", "/start"]

    def it_saves_a_redirected_page_once(site, tmp_path):
        site.redirects["/old"] = "/a"
        site.redirects["/out"] = "/elsewhere"
        site.pages["/start"] = page("Start", "hello", ["/old", "/a", "/out"])
        config = make_config(
            site, tmp_path, start="/start", max_depth=1, follow={site.host: ["^/(start|old|a|out)"]}
        )
        crawl(config)
        result = pages(config)
        assert site.hits["/a"] == 1
        assert result["/old"].status == Status.DONE
        assert result["/a"].reason == f"same page as {site.url}/old"
        assert result["/out"].status == Status.SKIPPED
        assert site.hits["/elsewhere"] == 1
        assert len(list((tmp_path / "local" / "pages").glob("*.md"))) == 2
