import shutil

import pytest
from fastapi.testclient import TestClient
from main import app
from src.crawler.config import Content, Topic

from tests.local_site import make_config, page
from tests.test_crawler import crawl


@pytest.fixture
def data_dir(site, tmp_path):
    tmp_path = tmp_path / "data"
    site.pages["/start"] = page("Start", "Добро пожаловать", ["/a", "/gone", "/xss"])
    site.pages["/xss"] = page("Script", "&lt;script&gt;alert(1)&lt;/script&gt; безопасный текст")
    config = make_config(
        site,
        tmp_path,
        start="/start",
        max_depth=1,
        content=Content(selector="article"),
        topics=[Topic(name="alpha", pattern="^/a")],
    )
    crawl(config)
    return tmp_path


@pytest.fixture
def viewer(data_dir):
    previous = app.state.data_dir
    app.state.data_dir = data_dir
    with TestClient(app) as client:
        yield client
    app.state.data_dir = previous


def describe_viewer():
    def it_lists_sites_with_counts(viewer):
        html = viewer.get("/").text
        assert 'href="/sites/local"' in html
        assert "done 3" in html
        assert "failed 1" in html

    def it_lists_a_sites_pages_in_lower_case_statuses(viewer):
        html = viewer.get("/sites/local").text
        assert "Page A" in html
        assert "DONE" not in html

    def it_searches_title_and_text_ignoring_case(viewer):
        assert "Start" in viewer.get("/sites/local", params={"q": "ДОБРО"}).text
        assert "Page A" not in viewer.get("/sites/local", params={"q": "ДОБРО"}).text
        assert "Page A" in viewer.get("/sites/local", params={"q": "alpha TEXT"}).text

    def it_filters_by_status_and_topic(viewer):
        by_topic = viewer.get("/sites/local", params={"topic": "alpha"}).text
        assert "Page A" in by_topic and "Start" not in by_topic
        failed = viewer.get("/sites/local", params={"status": "failed"}).text
        assert "/gone" in failed and "Page A" not in failed

    def it_shows_problems_with_reasons(viewer, site):
        html = viewer.get("/sites/local/problems").text
        assert "/gone" in html and "HTTP 404" in html
        assert f'href="{site.url}/a"' not in html

    def it_renders_a_page_from_its_markdown(viewer, site):
        listing = viewer.get("/sites/local", params={"q": "alpha"}).text
        link = listing.split('href="/sites/local/pages/', 1)[1].split('"', 1)[0]
        html = viewer.get(f"/sites/local/pages/{link}").text
        assert "<p>Alpha text</p>" in html
        assert f'href="{site.url}/a"' in html
        assert "fetched" in html
        assert "url:" not in html and "fetched_at:" not in html

    def it_shows_raw_html_in_saved_markdown_as_text(viewer, data_dir):
        listing = viewer.get("/sites/local", params={"q": "безопасный"}).text
        link = listing.split('href="/sites/local/pages/', 1)[1].split('"', 1)[0]
        saved = data_dir / "local" / "pages" / f"{link}.md"
        saved.write_text(
            saved.read_text(encoding="utf-8") + "\n<script>alert(1)</script>\n", encoding="utf-8"
        )
        html = viewer.get(f"/sites/local/pages/{link}").text
        assert "<script>alert" not in html
        assert "&lt;script&gt;alert" in html

    def it_answers_404_for_unknown_sites_and_pages(viewer):
        assert viewer.get("/sites/nope").status_code == 404
        assert viewer.get("/sites/local/pages/nope").status_code == 404

    def it_serves_nothing_outside_the_data_dir(viewer, data_dir):
        shutil.copy(data_dir / "local" / "crawl.db", data_dir.parent / "crawl.db")
        assert viewer.get("/sites/%2E%2E").status_code == 404

    def it_answers_404_when_the_markdown_file_is_gone(viewer, data_dir):
        listing = viewer.get("/sites/local", params={"q": "alpha"}).text
        link = listing.split('href="/sites/local/pages/', 1)[1].split('"', 1)[0]
        (data_dir / "local" / "pages" / f"{link}.md").unlink()
        assert viewer.get(f"/sites/local/pages/{link}").status_code == 404

    def it_works_on_phones_and_in_dark_mode(viewer):
        html = viewer.get("/").text
        assert 'name="viewport"' in html
        assert "prefers-color-scheme: dark" in html


def describe_serve_command():
    def it_reads_the_data_home_from_the_environment(monkeypatch, tmp_path):
        import uvicorn
        from src.cli import app as cli
        from typer.testing import CliRunner

        served = {}
        monkeypatch.setenv("SITEGRAB_HOME", str(tmp_path))
        monkeypatch.setattr(
            uvicorn, "run", lambda web, **_options: served.update(data_dir=web.state.data_dir)
        )
        previous = app.state.data_dir
        try:
            result = CliRunner().invoke(cli, ["serve"])
        finally:
            app.state.data_dir = previous
        assert result.exit_code == 0, result.output
        assert served["data_dir"] == tmp_path / "data"
