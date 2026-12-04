from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from pydantic import NaiveDatetime
from sqlalchemy import event, func, text, update
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.orm import registry
from sqlmodel import Field, SQLModel, col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from src.crawler.urls import slash_twin


class Status(StrEnum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    DONE = "done"
    FAILED = "failed"
    IP_BLOCKED = "ip_blocked"
    REFUSED = "refused"
    SKIPPED = "skipped"


TERMINAL = (Status.DONE, Status.FAILED, Status.IP_BLOCKED, Status.REFUSED, Status.SKIPPED)
PROBLEMS = (Status.FAILED, Status.IP_BLOCKED, Status.REFUSED)


# Own registry keeps crawl tables out of the app database's create_all.
class CrawlModel(SQLModel, registry=registry()):
    pass


class Page(CrawlModel, table=True):
    url: str = Field(primary_key=True)
    host: str = Field(default="", index=True)
    depth: int = 0
    status: Status = Field(default=Status.PENDING, index=True)
    attempts: int = 0
    next_attempt_at: float = 0.0
    reason: str = ""
    content_hash: str | None = None
    title: str | None = None
    topic: str | None = None
    slug: str | None = Field(default=None, unique=True)
    # Naive local time, as in databases written before sqlmodel began to require an explicit choice.
    fetched_at: NaiveDatetime | None = None
    updated_at: NaiveDatetime = Field(default_factory=datetime.now)


class HostState(CrawlModel, table=True):
    host: str = Field(primary_key=True)
    cooldown_until: float = 0.0
    streak: int = 0
    last_block_hash: str | None = None


class Store:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.engine: AsyncEngine = create_async_engine(f"sqlite+aiosqlite:///{path}")
        event.listen(self.engine.sync_engine, "connect", self._use_wal)

    # The progress reporter reads while the crawl writes; in WAL mode readers never block the writer.
    @staticmethod
    def _use_wal(connection: Any, _record: Any) -> None:
        cursor = connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.close()

    async def open(self, max_attempts: int) -> None:
        async with self.engine.begin() as conn:
            await conn.run_sync(CrawlModel.metadata.create_all)
        # A page in progress at start was cut off; counting it stops a page that kills the run from looping.
        async with self.session() as session:
            for page in (
                await session.exec(select(Page).where(col(Page.status) == Status.IN_PROGRESS))
            ).all():
                page.attempts += 1
                if page.attempts >= max_attempts:
                    page.status, page.reason = Status.FAILED, f"interrupted {page.attempts} times"
                else:
                    page.status = Status.PENDING
                session.add(page)
            await session.commit()

    async def close(self) -> None:
        await self.engine.dispose()

    def session(self) -> AsyncSession:
        return AsyncSession(self.engine, expire_on_commit=False)

    async def add(self, url: str, depth: int) -> bool:
        async with self.session() as session:
            if await self._find(session, url):
                return False
            session.add(Page(url=url, host=urlsplit(url).netloc, depth=depth))
            await session.commit()
            return True

    async def get(self, url: str) -> Page | None:
        async with self.session() as session:
            return await self._find(session, url)

    # "/a" and "/a/" are one page on almost every site; the first spelling seen is the one fetched.
    @staticmethod
    async def _find(session: AsyncSession, url: str) -> Page | None:
        query = select(Page).where(col(Page.url).in_([url, slash_twin(url)]))
        return (await session.exec(query)).first()

    async def count(self) -> int:
        async with self.session() as session:
            return (await session.exec(select(func.count()).select_from(Page))).one()

    async def counts(self) -> dict[str, int]:
        async with self.session() as session:
            rows = await session.exec(select(Page.status, func.count()).group_by(col(Page.status)))
            return {str(status): number for status, number in rows.all()}

    async def next_due(self, now: float, skip_hosts: set[str]) -> Page | None:
        async with self.session() as session:
            query = (
                select(Page)
                .where(
                    col(Page.status) == Status.PENDING,
                    col(Page.next_attempt_at) <= now,
                    col(Page.host).not_in(skip_hosts),
                )
                .order_by(col(Page.depth), col(Page.next_attempt_at), text("rowid"))
                .limit(1)
            )
            return (await session.exec(query)).first()

    async def earliest_retry_by_host(self, skip_hosts: set[str]) -> dict[str, float]:
        async with self.session() as session:
            query = (
                select(Page.host, func.min(Page.next_attempt_at))
                .where(col(Page.status) == Status.PENDING, col(Page.host).not_in(skip_hosts))
                .group_by(col(Page.host))
            )
            return dict((await session.exec(query)).all())

    async def ip_blocked_hosts(self) -> set[str]:
        async with self.session() as session:
            query = select(Page.host).where(col(Page.status) == Status.IP_BLOCKED).distinct()
            return set((await session.exec(query)).all())

    async def paused_hosts(self, now: float) -> dict[str, float]:
        async with self.session() as session:
            query = select(HostState).where(col(HostState.cooldown_until) > now)
            return {state.host: state.cooldown_until for state in (await session.exec(query)).all()}

    async def host(self, host: str) -> HostState:
        async with self.session() as session:
            return await session.get(HostState, host) or HostState(host=host)

    async def save_host(self, state: HostState) -> None:
        async with self.session() as session:
            await session.merge(state)
            await session.commit()

    async def save(self, page: Page) -> None:
        page.updated_at = datetime.now()
        async with self.session() as session:
            await session.merge(page)
            await session.commit()

    async def pages(self, *statuses: Status) -> list[Page]:
        async with self.session() as session:
            query = select(Page).order_by(col(Page.url))
            if statuses:
                query = query.where(col(Page.status).in_(statuses))
            return list((await session.exec(query)).all())

    async def requeue(self, status: Status) -> int:
        async with self.engine.begin() as conn:
            result = await conn.execute(
                update(Page)
                .where(col(Page.status) == status)
                .values(status=Status.PENDING, attempts=0, next_attempt_at=0.0)
            )
            return result.rowcount
