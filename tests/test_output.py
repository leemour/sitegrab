import asyncio
import csv

from src.crawler.config import Content, Topic
from src.crawler.crawler import Crawler
from src.crawler.store import Status

from tests.local_site import FAST, make_config


def run(config, **options) -> list[str]:
    lines: list[str] = []
    asyncio.run(Crawler(config, echo=lines.append, **options).run())
    return lines


def describe_output():
    def it_writes_html_markdown_index_and_status(site, tmp_path):
        config = make_config(
            site,
            tmp_path,
            content=Content(selector="article", strip=["h1"]),
            topics=[Topic(name="alpha", pattern="^/a")],
            limits=FAST.model_copy(update={"progress_every": 0.1}),
        )
        lines = run(config)
        out = tmp_path / "local"

        assert lines[0] == f"status: {out / 'status.csv'}"
        assert any(line.startswith("progress: ") for line in lines)

        markdown = next((out / "pages").glob("a-????????.md")).read_text()
        assert markdown.startswith(f'---\nurl: "{site.url}/a"\ntitle: "Page A"\nfetched_at: "')
        assert 'topic: "alpha"' in markdown
        assert "Alpha text" in markdown
        assert "# Page A" not in markdown
        assert "/a/child" not in markdown
        assert "<nav>" in next((out / "pages").glob("a-????????.html")).read_text()
        assert next((out / "pages").glob("index-????????.md"))
        assert next((out / "pages").glob("a-child-????????.md"))

        index = (out / "INDEX.md").read_text()
        assert index.index("## alpha") < index.index("## other")
        assert "- [Page A](pages/a-" in index
        assert f".md) — {site.url}/a\n" in index
        assert "Flaky" in index
        assert "/error" not in index

        with (out / "status.csv").open() as file:
            rows = list(csv.DictReader(file))
        assert len(rows) == len({row["url"] for row in rows}) == 10
        statuses = {row["url"].removeprefix(site.url): row["status"] for row in rows}
        assert statuses["/a"] == Status.DONE
        assert statuses["/error"] == Status.FAILED

    def it_keeps_one_status_row_per_url_across_runs(site, tmp_path):
        config = make_config(site, tmp_path)
        run(config)
        run(config, requeue=[Status.FAILED])
        with (tmp_path / "local" / "status.csv").open() as file:
            urls = [row["url"] for row in csv.DictReader(file)]
        assert len(urls) == len(set(urls)) == 10
