import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from src.crawler.store import Status

PROBLEM_STATUSES = tuple(status.name for status in Status if status is not Status.DONE)


@dataclass
class SiteSummary:
    name: str
    counts: dict[str, int]
    last_run: str | None


@dataclass
class Row:
    url: str
    status: str
    title: str
    topic: str | None
    slug: str | None
    reason: str
    fetched_at: str | None


class SavedSite:
    """Read-only view of one data/<site>/ folder: its crawl.db and pages/*.md."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.name = folder.name

    @classmethod
    def all(cls, data_dir: Path) -> list[SavedSite]:
        if not data_dir.is_dir():
            return []
        return [cls(path.parent) for path in sorted(data_dir.glob("*/crawl.db"))]

    @classmethod
    def find(cls, data_dir: Path, name: str) -> SavedSite | None:
        # Only folders found by the scan are served, so a crafted name cannot reach outside data_dir.
        return next((site for site in cls.all(data_dir) if site.name == name), None)

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(f"file:{self.folder / 'crawl.db'}?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        try:
            yield connection
        finally:
            connection.close()

    def summary(self) -> SiteSummary:
        with self._db() as db:
            counts = {
                row[0].lower(): row[1] for row in db.execute("select status, count(*) from page group by 1")
            }
            last_run = db.execute("select max(updated_at) from page").fetchone()[0]
        return SiteSummary(self.name, counts, last_run[:16] if last_run else None)

    def topics(self) -> list[str]:
        with self._db() as db:
            return [
                row[0]
                for row in db.execute("select distinct topic from page where topic is not null order by 1")
            ]

    def rows(self, status: str = "", topic: str = "", query: str = "", problems: bool = False) -> list[Row]:
        sql = "select url, status, title, topic, slug, reason, fetched_at from page where 1 = 1"
        args: list[str] = []
        if problems:
            sql += f" and status in ({','.join('?' * len(PROBLEM_STATUSES))})"
            args += PROBLEM_STATUSES
        if status:
            sql += " and status = ?"
            args.append(status.upper())
        if topic:
            sql += " and topic = ?"
            args.append(topic)
        with self._db() as db:
            found = [self._row(record) for record in db.execute(sql + " order by title, url", args)]
        if query:
            # SQLite LIKE folds case for ASCII only; Russian help pages need Python's casefold.
            words = query.casefold().split()
            found = [row for row in found if all(word in self._haystack(row) for word in words)]
        return found

    def markdown(self, slug: str) -> tuple[Row, str] | None:
        with self._db() as db:
            record = db.execute(
                "select url, status, title, topic, slug, reason, fetched_at from page where slug = ?", [slug]
            ).fetchone()
        path = self.folder / "pages" / f"{slug}.md"
        if record is None or not path.exists():
            return None
        text = path.read_text(encoding="utf-8")
        if text.startswith("---\n"):
            text = text.split("\n---\n", 1)[-1]
        return self._row(record), text

    def _haystack(self, row: Row) -> str:
        text = ""
        if row.slug:
            path = self.folder / "pages" / f"{row.slug}.md"
            text = path.read_text(encoding="utf-8") if path.exists() else ""
        return f"{row.title}\n{text}".casefold()

    @staticmethod
    def _row(record: sqlite3.Row) -> Row:
        return Row(
            url=record["url"],
            status=record["status"].lower(),
            title=record["title"] or "",
            topic=record["topic"],
            slug=record["slug"],
            reason=record["reason"] or "",
            fetched_at=record["fetched_at"][:16] if record["fetched_at"] else None,
        )
