from pathlib import Path

import pytest
from pydantic import ValidationError
from src.crawler.config import Block, Content, SiteConfig, Topic
from src.crawler.crawler import Crawler, Judge, Outcome
from src.crawler.document import Document
from src.crawler.fetch import Fetched
from src.crawler.store import Status

from tests.local_site import make_config, page
from tests.test_crawler import crawl, pages

HELP = Path(__file__).parent / "sites" / "example-help.toml"
LONG = "A page with enough words to count as real text. " * 2


def judge(config: SiteConfig, html: str, has_links: bool = False) -> Outcome:
    fetched = Fetched(url="https://x.test/", status=200, content=html.encode(), content_type="text/html")
    document = Document(fetched.url, fetched.content, config.content, "utf-8")
    return Judge(config)(fetched, document, has_links=has_links).outcome


def describe_block_rules():
    def it_matches_titles_and_phrases_ignoring_case():
        config = SiteConfig(name="x", start_urls=["https://x.test/"], block=Block(titles=["captcha"]))
        assert judge(config, page("CAPTCHA check", "some text here")) is Outcome.BLOCKED

    def it_counts_short_text_as_empty_when_min_text_is_set():
        config = SiteConfig(name="x", start_urls=["https://x.test/"], block=Block(min_text=150))
        assert judge(config, page("Short", "only a few words")) is Outcome.EMPTY

    def it_takes_hubs_by_links_in_the_content_only(site, tmp_path):
        site.pages["/start"] = (
            f"<html><body><main>{LONG} <a href='/hub'>h</a> <a href='/overloaded'>o</a></main></body></html>"
        )
        site.pages["/hub"] = (
            "<html><body><nav><a href='/a'>A</a></nav><main><a href='/article'>C</a></main></body></html>"
        )
        site.pages["/overloaded"] = "<html><body><nav><a href='/a'>A</a></nav><main></main></body></html>"
        site.pages["/article"] = f"<html><body><main>{LONG}</main></body></html>"
        content = Content(selector="main", strip=["nav"])
        config = make_config(
            site, tmp_path, start="/start", content=content, block=Block(hub="content", min_text=50)
        )
        crawl(config)
        result = pages(config)
        assert result["/hub"].status == Status.DONE
        assert result["/overloaded"].status == Status.FAILED
        assert result["/article"].status == Status.DONE


def describe_topics():
    def it_rejects_a_topic_with_nothing_to_match():
        with pytest.raises(ValidationError):
            Topic(name="empty")

    def it_tags_by_title_or_text():
        config = SiteConfig(
            name="x", start_urls=["https://x.test/"], topics=[Topic(name="ads", text="(?i)реклам")]
        )
        assert config.topic_for("https://x.test/articles/1", "Платная РЕКЛАМА", "") == "ads"
        assert config.topic_for("https://x.test/articles/2", "Профиль", "про профиль") is None


def describe_strict_site_file():
    def it_follows_only_the_listed_paths_per_host():
        config = SiteConfig.load(HELP)
        assert config.start_urls == ["https://help.example.com/", "https://feeds.example.com/format"]
        assert config.follows("https://help.example.com/articles/101")
        assert config.follows("https://help.example.com/sections/12")
        assert not config.follows("https://help.example.com/articles/101/comments")
        assert config.follows("https://feeds.example.com/format/cars")
        assert not config.follows("https://www.example.com/catalog")
        assert config.browser == "always"
        assert config.block.hub == "content"
        assert config.tunnel and config.tunnel.ssh_port == 22
        assert config.limits.delay == 2.0

    def it_flags_block_pages_by_title():
        config = SiteConfig.load(HELP)
        assert judge(config, page("Доступ ограничен", "x " * 200)) is Outcome.BLOCKED
        assert judge(config, page("Проверка браузера", "x " * 200)) is Outcome.BLOCKED
        assert judge(config, page("Возникла проблема с IP", "x " * 200)) is Outcome.IP_BLOCKED

    def it_saves_articles_that_talk_about_ip_problems_or_captcha():
        config = SiteConfig.load(HELP)
        article = "Если возникла проблема с IP или доступ ограничен, введите капчу. " * 5
        html = f"<html><head><title>Вход в профиль</title></head><body><main>{article}</main></body></html>"
        assert judge(config, html) is Outcome.OK
        assert judge(config, html.replace("Вход в профиль", "Капча при входе")) is Outcome.OK

    def it_keeps_the_article_and_drops_the_feedback_widget():
        config = SiteConfig.load(HELP)
        body = "Как подключить выгрузку фида. " * 10
        html = (
            f"<html><head><title>Фиды</title></head><body><nav>menu</nav><main><h1>Фиды</h1>"
            f"<p>{body}</p><div class='article-rate-root'>Была ли статья полезной?</div></main></body></html>"
        )
        document = Document("https://help.example.com/articles/1", html.encode(), config.content, "utf-8")
        assert "Как подключить" in document.markdown
        assert "полезной" not in document.markdown
        assert config.topic_for(document.url, document.title, document.text) == "feeds"

    def it_falls_back_to_body_on_autoload_pages_without_main():
        config = SiteConfig.load(HELP)
        text = "Выберите формат фида для выгрузки каталога товаров. " * 4
        html = f"<html><head><title>Фиды</title></head><body><nav>menu</nav>{text}</body></html>"
        document = Document("https://feeds.example.com/format/cars", html.encode(), config.content, "utf-8")
        assert "Выберите формат" in document.markdown
        assert "menu" not in document.markdown


ARTICLE_IN_MAIN = """<html><head><title>Общий доступ — Справка</title></head><body>
<header><a href="/">Справка</a></header>
<main class="page-content-a1"><div class="region-root-b2" role="region">
<div class="container-root-c3">
<div class="page-breadcrumbs-root"><a href="/partitions/7">Профиль</a>
<a href="/sections/12">Доступ</a></div>
<h1>Общий доступ к аккаунту</h1>
<h2>Что такое общий доступ</h2>
<p>Это инструмент, который позволяет пригласить близкого человека в свой профиль.
Приглашенный сможет размещать объявления и получит другие <a href="/articles/303">права</a>.</p>
<ul><li>Размещать объявления от имени профиля.</li><li>Отвечать на сообщения покупателей.</li></ul>
<h2>Как пригласить</h2>
<p>Откройте настройки профиля и выберите раздел с доступом, затем отправьте приглашение по номеру.</p>
</div></div></main></body></html>"""


def describe_extraction_inside_main():
    def it_keeps_headings_lists_and_links_of_an_article_inside_main():
        config = SiteConfig.load(HELP)
        document = Document(
            "https://help.example.com/articles/202", ARTICLE_IN_MAIN.encode(), config.content, "utf-8"
        )
        markdown = document.markdown
        assert "## Что такое общий доступ" in markdown
        assert "](https://help.example.com/articles/303)" in markdown
        assert "- Размещать объявления" in markdown
        assert len(markdown.splitlines()) > 5

    def it_does_not_take_an_overloaded_page_with_breadcrumbs_for_a_hub():
        config = SiteConfig.load(HELP)
        overloaded = (
            "<html><head><title>Справка</title></head><body><main>"
            "<div class='page-breadcrumbs-root'><a href='/partitions/7'>Профиль</a>"
            "<a href='/sections/12'>Доступ</a></div><p>Слишком много запросов</p></main></body></html>"
        )
        fetched = Fetched(
            url="https://help.example.com/articles/1",
            status=200,
            content=overloaded.encode(),
            content_type="text/html",
        )
        crawler = Crawler(config, echo=lambda _line: None)
        document = crawler._document(fetched)
        assert (
            crawler.judge(fetched, document, has_links=crawler._hub_links(document)).outcome is Outcome.EMPTY
        )


def describe_text_fallback():
    def it_keeps_line_breaks_between_blocks():
        html = "<html><body><article><h1>Тариф</h1><p>Один</p><ul><li>два</li></ul></article></body></html>"
        document = Document("https://x.test/", html.encode(), Content(selector="article"), "utf-8")
        assert document._plain_text().splitlines() == ["Тариф", "Один", "два"]


PARTITION_IN_MAIN = """<html><head><title>Уведомления — Справка</title></head><body>
<main class="page-content-a1"><div class="region-root-b2" role="region">
<div class="container-root-c3"><div class="nav-content-d4">
<h3 class="heading-e5">Уведомления</h3><ul class="list-root-f6">
<li class="list-item-g7"><a href="/articles/404"><span>Как включить уведомления</span></a></li>
<li class="list-item-g7"><a href="/articles/405"><span>Как отключить уведомления</span></a></li>
</ul></div></div></div></main></body></html>"""


def describe_link_lists():
    def it_keeps_the_links_and_list_of_a_partition_page():
        config = SiteConfig.load(HELP)
        document = Document(
            "https://help.example.com/partitions/6", PARTITION_IN_MAIN.encode(), config.content, "utf-8"
        )
        markdown = document.markdown
        assert "### Уведомления" in markdown
        assert "- [Как включить уведомления](https://help.example.com/articles/404)" in markdown
        assert "- [Как отключить уведомления](https://help.example.com/articles/405)" in markdown

    def it_leaves_articles_to_trafilatura(monkeypatch):
        import markdownify

        def refuse(*_args, **_kwargs):
            raise AssertionError("article went to markdownify")

        monkeypatch.setattr(markdownify, "markdownify", refuse)
        config = SiteConfig.load(HELP)
        document = Document(
            "https://help.example.com/articles/202", ARTICLE_IN_MAIN.encode(), config.content, "utf-8"
        )
        assert "](https://help.example.com/articles/303)" in document.markdown
