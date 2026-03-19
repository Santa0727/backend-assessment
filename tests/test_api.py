"""
Integration tests for the API endpoints using FastAPI TestClient with mocked dependencies.
"""

import json
import uuid
from datetime import date, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app
from app.models import MarketEvent
from app.schemas import EventsResponse, MarketEventSchema, SyncResponse


def make_db_event(**kwargs) -> MarketEvent:
    defaults = {
        "id": uuid.uuid4(),
        "symbol": "AAPL",
        "event_type": "earnings",
        "event_date": date(2026, 1, 20),
        "title": "AAPL Earnings",
        "details": {"eps_estimate": 2.5},
        "source": "provider_a",
        "created_at": datetime(2026, 1, 15, 10, 0, 0),
        "updated_at": datetime(2026, 1, 15, 10, 0, 0),
    }
    defaults.update(kwargs)
    event = MagicMock(spec=MarketEvent)
    for k, v in defaults.items():
        setattr(event, k, v)
    return event


# ── GET /api/v1/events ────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_list_events_cache_miss(monkeypatch):
    event = make_db_event()

    mock_cache = AsyncMock()
    mock_cache.get.return_value = None  # cache miss
    mock_cache.set = AsyncMock()

    mock_db = AsyncMock()
    # count query returns 1
    mock_count_result = MagicMock()
    mock_count_result.scalar_one.return_value = 1
    # events query returns our event
    mock_events_result = MagicMock()
    mock_events_result.scalars.return_value.all.return_value = [event]
    mock_db.execute.side_effect = [mock_count_result, mock_events_result]

    from app.cache import get_redis
    from app.database import get_db

    app.dependency_overrides[get_db] = lambda: mock_db
    app.dependency_overrides[get_redis] = lambda: mock_cache

    try:
        async with AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get("/api/v1/events")

        assert response.status_code == 200
        assert response.headers.get("x-cache") == "MISS"
        data = response.json()
        assert data["total"] == 1
        assert data["limit"] == 50
        assert data["offset"] == 0
        assert data["has_more"] is False
        assert len(data["data"]) == 1
        assert data["data"][0]["symbol"] == "AAPL"
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_list_events_cache_hit(monkeypatch):
    cached_payload = {
        "data": [{
            "id": str(uuid.uuid4()),
            "symbol": "AAPL",
            "event_type": "earnings",
            "event_date": "2026-01-20",
            "title": "AAPL Earnings",
            "details": {},
            "created_at": "2026-01-15T10:00:00",
        }],
        "total": 1,
        "limit": 50,
        "offset": 0,
        "has_more": False,
    }

    mock_cache = AsyncMock()
    mock_cache.get.return_value = json.dumps(cached_payload)

    mock_db = AsyncMock()

    from app.cache import get_redis
    from app.database import get_db

    app.dependency_overrides[get_db] = lambda: mock_db
    app.dependency_overrides[get_redis] = lambda: mock_cache

    try:
        async with AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get("/api/v1/events")

        assert response.status_code == 200
        assert response.headers.get("x-cache") == "HIT"
        # DB should not have been called
        mock_db.execute.assert_not_called()
    finally:
        app.dependency_overrides.clear()


# ── GET /api/v1/events/{event_id} ─────────────────────────────────────────────

@pytest.mark.asyncio
async def test_get_event_found():
    event = make_db_event()
    event_id = event.id

    mock_db = AsyncMock()
    mock_db.get.return_value = event

    from app.database import get_db

    app.dependency_overrides[get_db] = lambda: mock_db

    try:
        async with AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get(f"/api/v1/events/{event_id}")

        assert response.status_code == 200
        data = response.json()
        assert data["symbol"] == "AAPL"
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_get_event_not_found():
    mock_db = AsyncMock()
    mock_db.get.return_value = None

    from app.database import get_db

    app.dependency_overrides[get_db] = lambda: mock_db

    try:
        async with AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get(f"/api/v1/events/{uuid.uuid4()}")

        assert response.status_code == 404
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_get_event_invalid_uuid():
    mock_db = AsyncMock()

    from app.database import get_db

    app.dependency_overrides[get_db] = lambda: mock_db

    try:
        async with AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get("/api/v1/events/not-a-uuid")

        assert response.status_code == 400
    finally:
        app.dependency_overrides.clear()


# ── POST /api/v1/events/sync ─────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_sync_skips_recently_synced_symbols():
    import time

    mock_cache = AsyncMock()
    mock_cache.get_last_sync.return_value = time.time() - 60  # synced 60s ago, within 1hr cooldown
    mock_db = AsyncMock()

    from app.cache import get_redis
    from app.database import get_db

    app.dependency_overrides[get_db] = lambda: mock_db
    app.dependency_overrides[get_redis] = lambda: mock_cache

    try:
        async with AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post(
                "/api/v1/events/sync",
                json={"symbols": ["AAPL"], "force": False},
            )

        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "completed"
        assert "AAPL" in data["symbols_skipped"]
        assert data["symbols_synced"] == []
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_sync_force_ignores_cooldown():
    import time

    mock_cache = AsyncMock()
    mock_cache.get_last_sync.return_value = time.time() - 60  # recently synced
    mock_cache.set_last_sync = AsyncMock()
    mock_db = AsyncMock()
    mock_db.execute = AsyncMock()
    mock_db.commit = AsyncMock()

    from app.cache import get_redis
    from app.database import get_db

    app.dependency_overrides[get_db] = lambda: mock_db
    app.dependency_overrides[get_redis] = lambda: mock_cache

    # Patch the provider fetches to return empty lists quickly
    with patch("app.services.sync_service._fetch_all_provider_a", new=AsyncMock(return_value=[])), \
         patch("app.services.sync_service._fetch_all_provider_b", new=AsyncMock(return_value=[])):

        try:
            async with AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                response = await client.post(
                    "/api/v1/events/sync",
                    json={"symbols": ["AAPL"], "force": True},
                )

            assert response.status_code == 200
            data = response.json()
            assert "AAPL" in data["symbols_synced"]
            assert data["symbols_skipped"] == []
        finally:
            app.dependency_overrides.clear()


# ── GET /api/v1/health ────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_health_ok():
    mock_db = AsyncMock()
    mock_result = MagicMock()
    mock_db.execute.return_value = mock_result

    mock_cache = AsyncMock()
    mock_cache.ping.return_value = True

    from app.cache import get_redis
    from app.database import get_db

    app.dependency_overrides[get_db] = lambda: mock_db
    app.dependency_overrides[get_redis] = lambda: mock_cache

    try:
        async with AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get("/api/v1/health")

        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "ok"
        assert data["db"] is True
        assert data["redis"] is True
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_health_degraded_when_redis_down():
    mock_db = AsyncMock()
    mock_db.execute = AsyncMock()

    mock_cache = AsyncMock()
    mock_cache.ping.return_value = False

    from app.cache import get_redis
    from app.database import get_db

    app.dependency_overrides[get_db] = lambda: mock_db
    app.dependency_overrides[get_redis] = lambda: mock_cache

    try:
        async with AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get("/api/v1/health")

        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "degraded"
        assert data["redis"] is False
    finally:
        app.dependency_overrides.clear()
