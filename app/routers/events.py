import json
import logging
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.cache import RedisCache, get_redis, make_cache_key
from app.config import Settings, get_settings
from app.database import get_db
from app.models import MarketEvent
from app.schemas import EventsResponse, MarketEventSchema, SyncRequest, SyncResponse
from app.services.sync_service import run_sync

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get("/events", response_model=EventsResponse)
async def list_events(
    response: Response,
    symbols: str | None = Query(None, description="Comma-separated ticker symbols"),
    event_type: str | None = Query(None, description="earnings, dividend, split, economic"),
    from_date: date | None = Query(None),
    to_date: date | None = Query(None),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
    cache: RedisCache = Depends(get_redis),
) -> EventsResponse | JSONResponse:
    cache_params = {
        "symbols": symbols,
        "event_type": event_type,
        "from_date": str(from_date) if from_date else None,
        "to_date": str(to_date) if to_date else None,
        "limit": limit,
        "offset": offset,
    }
    cache_key = make_cache_key(cache_params)

    cached = await cache.get(cache_key)
    if cached is not None:
        return JSONResponse(content=json.loads(cached), headers={"X-Cache": "HIT"})

    # Build query
    stmt = select(MarketEvent)
    count_stmt = select(func.count()).select_from(MarketEvent)

    if symbols:
        symbol_list = [s.strip().upper() for s in symbols.split(",") if s.strip()]
        stmt = stmt.where(MarketEvent.symbol.in_(symbol_list))
        count_stmt = count_stmt.where(MarketEvent.symbol.in_(symbol_list))

    if event_type:
        stmt = stmt.where(MarketEvent.event_type == event_type)
        count_stmt = count_stmt.where(MarketEvent.event_type == event_type)

    if from_date:
        stmt = stmt.where(MarketEvent.event_date >= from_date)
        count_stmt = count_stmt.where(MarketEvent.event_date >= from_date)

    if to_date:
        stmt = stmt.where(MarketEvent.event_date <= to_date)
        count_stmt = count_stmt.where(MarketEvent.event_date <= to_date)

    total_result = await db.execute(count_stmt)
    total = total_result.scalar_one()

    stmt = stmt.order_by(MarketEvent.event_date.asc()).limit(limit).offset(offset)
    events_result = await db.execute(stmt)
    events = events_result.scalars().all()

    result = EventsResponse(
        data=[MarketEventSchema.model_validate(e) for e in events],
        total=total,
        limit=limit,
        offset=offset,
        has_more=(offset + limit) < total,
    )

    result_json = result.model_dump_json()
    await cache.set(cache_key, result_json, ttl=300)

    response.headers["X-Cache"] = "MISS"
    return result


@router.get("/events/{event_id}", response_model=MarketEventSchema)
async def get_event(
    event_id: str,
    db: AsyncSession = Depends(get_db),
) -> MarketEventSchema:
    import uuid as _uuid

    try:
        uid = _uuid.UUID(event_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid event ID format")

    event = await db.get(MarketEvent, uid)
    if event is None:
        raise HTTPException(status_code=404, detail="Event not found")

    return MarketEventSchema.model_validate(event)


@router.post("/events/sync", response_model=SyncResponse)
async def sync_events(
    request: SyncRequest,
    db: AsyncSession = Depends(get_db),
    cache: RedisCache = Depends(get_redis),
    settings: Settings = Depends(get_settings),
) -> SyncResponse:
    return await run_sync(request, db, cache, settings)


@router.get("/health")
async def health(
    db: AsyncSession = Depends(get_db),
    cache: RedisCache = Depends(get_redis),
) -> dict:
    db_ok = False
    redis_ok = False

    try:
        await db.execute(select(func.now()))
        db_ok = True
    except Exception as exc:
        logger.error("DB health check failed: %s", exc)

    redis_ok = await cache.ping()

    status = "ok" if db_ok and redis_ok else "degraded"
    return {"status": status, "db": db_ok, "redis": redis_ok}
