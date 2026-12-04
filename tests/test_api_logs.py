from datetime import UTC, datetime

from fastapi.testclient import TestClient
from sqlmodel.ext.asyncio.session import AsyncSession
from src.db import engine
from src.models import APILog


def _insert(client: TestClient, *logs: APILog) -> list[int]:
    async def run() -> list[int]:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            session.add_all(logs)
            await session.commit()
            return [log.id for log in logs if log.id is not None]

    # The engine's pooled connections belong to the app's event loop.
    assert client.portal
    return client.portal.call(run)


def _log(path: str, status: int, method: str = "GET") -> APILog:
    return APILog(
        method=method,
        path=path,
        status_code=status,
        duration_ms=10,
        created_at=datetime.now(UTC).replace(tzinfo=None),
    )


def describe_api_logs():
    def it_lists_and_filters(client):
        _insert(client, _log("/a", 200), _log("/b", 500, "POST"))
        everything = client.get("/v1/api-logs").json()
        assert everything["total"] >= 2
        failed = client.get(
            "/v1/api-logs", params={"status_code": 500, "method": "post", "path": "/b"}
        ).json()
        assert {item["path"] for item in failed["items"]} == {"/b"}

    def it_reads_and_deletes_one(client):
        [log_id] = _insert(client, _log("/c", 201))
        assert client.get(f"/v1/api-logs/{log_id}").json()["path"] == "/c"
        assert client.delete(f"/v1/api-logs/{log_id}").status_code == 204
        assert client.get(f"/v1/api-logs/{log_id}").status_code == 404
        assert client.delete(f"/v1/api-logs/{log_id}").status_code == 404

    def it_summarises(client):
        _insert(client, _log("/d", 200), _log("/d", 404))
        stats = client.get("/v1/api-logs/stats/summary").json()
        assert stats["total_requests"] >= 2
        assert stats["requests_by_path"]["/d"] == 2
