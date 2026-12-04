import os
from pathlib import Path

from src.cli import app
from src.crawler.store import Status
from typer.testing import CliRunner

from tests.test_crawler import pages

SITE = """
name = "help"
start_urls = ["https://help.example.test/"]
query_params = []
[follow]
"help.example.test" = ['^/(articles|sections)/\\d+$']
[content]
selector = "main"
strip = ["nav"]
[block]
min_text = 100
hub = "content"
"""

ARTICLE = (
    "<html><head><title>{title}</title></head><body><main><nav><a href='/sections/9'>Раздел</a></nav>"
    "<h1>{title}</h1><p>{text}</p></main></body></html>"
)


def save(folder: Path, name: str, url: str | None, title: str, text: str, mtime: int = 1_700_000_000) -> None:
    html = folder / f"{name}.html"
    html.write_text(ARTICLE.format(title=title, text=text), encoding="utf-8")
    os.utime(html, (mtime, mtime))
    if url:
        (folder / f"{name}.md").write_text(f'---\nurl: {url}\ntitle: "{title}"\n---\n\nold markdown\n')


def describe_import():
    def it_adopts_saved_pages_without_fetching(tmp_path):
        source = tmp_path / "ruby-pages"
        source.mkdir()
        long_text = "Как продвигать объявления на площадке. " * 10
        save(source, "home", "https://help.example.test/", "Помощь", long_text)
        save(source, "a1", "https://help.example.test:443/articles/1", "Продвижение", long_text)
        save(source, "a1-copy", "https://help.example.test/articles/1/", "Продвижение", long_text)
        save(source, "a2", "https://help.example.test/articles/2", "Пусто", "мало текста")
        save(source, "orphan", None, "Без md", long_text)
        save(source, "out", "https://help.example.test/blog/5", "Блог", long_text)
        before = sorted((path.name, path.stat().st_mtime) for path in source.iterdir())
        site_file = tmp_path / "help.toml"
        site_file.write_text(SITE)

        args = ["import", str(site_file), str(source), "--data-dir", str(tmp_path / "data")]
        result = CliRunner().invoke(app, args)
        assert result.exit_code == 0, result.output
        assert "done=2" in result.stdout
        assert "duplicate=1" in result.stdout
        assert "rejected=1" in result.stdout
        assert "no_url=1" in result.stdout
        assert "outside_rules=1" in result.stdout

        from src.crawler.config import SiteConfig

        config = SiteConfig.load(site_file)
        config.data_dir = tmp_path / "data"
        stored = {item.url: item for item in pages(config).values()}
        article = (
            stored.get("https://help.example.test/articles/1")
            or stored["https://help.example.test/articles/1/"]
        )
        assert article.status == Status.DONE
        assert (article.depth, stored["https://help.example.test/"].depth) == (1, 0)
        assert article.fetched_at and article.fetched_at.year == 2023
        rejected = stored["https://help.example.test/articles/2"]
        assert (rejected.status, rejected.reason) == (Status.PENDING, "import rejected: empty text")
        assert stored["https://help.example.test/sections/9"].status == Status.PENDING
        markdown = next((tmp_path / "data" / "help" / "pages").glob("articles-1-*.md")).read_text(
            encoding="utf-8"
        )
        assert "Как продвигать" in markdown and "old markdown" not in markdown
        assert "Раздел" not in markdown
        assert (tmp_path / "data" / "help" / "INDEX.md").exists()
        assert sorted((path.name, path.stat().st_mtime) for path in source.iterdir()) == before

        again = CliRunner().invoke(app, args)
        assert "duplicate=3" in again.stdout
