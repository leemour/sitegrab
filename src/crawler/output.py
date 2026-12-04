import csv
import hashlib
import json
import re
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote, urlsplit

from src.crawler.document import Document
from src.crawler.store import Page

CYRILLIC = dict(
    zip(
        "абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
        "a b v g d e e zh z i y k l m n o p r s t u f kh ts ch sh sch - y - e yu ya".split(),
        strict=True,
    )
)
CYRILLIC["ъ"] = CYRILLIC["ь"] = ""


def slug_for(url: str, home_host: str) -> str:
    parts = urlsplit(url)
    readable = unquote(parts.path).lower()
    if parts.query:
        readable += f"-{unquote(parts.query).lower()}"
    if parts.netloc != home_host:
        readable = f"{parts.netloc}-{readable}"
    readable = "".join(CYRILLIC.get(char, char) for char in readable)
    readable = re.sub(r"[^a-z0-9]+", "-", readable).strip("-")[:80].strip("-") or "index"
    return f"{readable}-{hashlib.sha1(url.encode(), usedforsecurity=False).hexdigest()[:8]}"


class PageWriter:
    def __init__(self, output_dir: Path) -> None:
        self.pages_dir = output_dir / "pages"
        self.pages_dir.mkdir(parents=True, exist_ok=True)

    def write(self, page: Page, document: Document) -> None:
        assert page.slug and page.fetched_at
        (self.pages_dir / f"{page.slug}.html").write_bytes(document.raw)
        front = {
            "url": page.url,
            "title": page.title or "",
            "fetched_at": page.fetched_at.isoformat(timespec="seconds"),
        }
        if page.topic:
            front["topic"] = page.topic
        # JSON strings are valid YAML scalars, which keeps quoting safe for any title.
        header = "\n".join(f"{key}: {json.dumps(value, ensure_ascii=False)}" for key, value in front.items())
        (self.pages_dir / f"{page.slug}.md").write_text(
            f"---\n{header}\n---\n\n{document.markdown}\n", encoding="utf-8"
        )


class StatusCsv:
    COLUMNS = ("url", "status", "detail", "time")

    def __init__(self, path: Path) -> None:
        self.path = path

    def rewrite(self, pages: Iterable[Page]) -> None:
        with self.path.open("w", newline="", encoding="utf-8") as file:
            writer = csv.writer(file)
            writer.writerow(self.COLUMNS)
            writer.writerows(self._row(page) for page in pages)

    def append(self, page: Page) -> None:
        with self.path.open("a", newline="", encoding="utf-8") as file:
            csv.writer(file).writerow(self._row(page))

    @staticmethod
    def _row(page: Page) -> tuple[str, str, str, str]:
        return page.url, str(page.status), page.reason, page.updated_at.isoformat(timespec="seconds")


class IndexWriter:
    def __init__(self, path: Path, site_name: str) -> None:
        self.path = path
        self.site_name = site_name

    def write(self, pages: Iterable[Page]) -> None:
        by_topic: dict[str, list[Page]] = {}
        for page in pages:
            by_topic.setdefault(page.topic or "other", []).append(page)
        lines = [f"# {self.site_name}", "", f"Updated {datetime.now().isoformat(timespec='seconds')}."]
        for topic in sorted(by_topic, key=lambda name: (name == "other", name)):
            lines += ["", f"## {topic}", ""]
            for page in sorted(by_topic[topic], key=lambda item: item.url):
                if not page.slug:
                    continue
                label = (page.title or page.url).replace("[", "\\[").replace("]", "\\]")
                lines.append(f"- [{label}](pages/{page.slug}.md) — {page.url}")
        self.path.write_text("\n".join(lines) + "\n", encoding="utf-8")
