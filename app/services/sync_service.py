"""
Orchestrates fetching from both providers, normalizing, deduplicating, and upserting into DB.
"""

import asyncio
import logging
import time
import uuid
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.cache import RedisCache
from app.config import Settings
from app.models import MarketEvent
from app.schemas import SyncRequest, SyncResponse
from app.services.normalizer import NormalizedEvent, normalize_provider_a, normalize_provider_b
from providers.provider_a import ProviderA
from providers.provider_a import ProviderUnavailableError as AUnavailable
from providers.provider_a import RateLimitError as ARateLimit
from providers.provider_b import ProviderB
from providers.provider_b import ProviderTimeoutError as BTimeout
from providers.provider_b import RateLimitError as BRateLimit

logger = logging.getLogger(__name__)

BATCH_SIZE = 100


async def _with_retry(coro_fn, max_attempts: int = 3, base_delay: float = 1.0):
    """Retry a coroutine function on transient errors with exponential backoff."""
    last_exc: Exception | None = None
    for attempt in range(max_attempts):
        try:
            return await coro_fn()
        except (AUnavailable, BTimeout) as exc:
            last_exc = exc
            if attempt < max_attempts - 1:
                await asyncio.sleep(base_delay * (2**attempt))
        except (ARateLimit, BRateLimit) as exc:
            last_exc = exc
            retry_after = getattr(exc, "retry_after", 30)
            logger.warning("Rate limit hit, sleeping %ds", retry_after)
            await asyncio.sleep(retry_after)
            # one retry after sleeping
            if attempt < max_attempts - 1:
                continue
    raise last_exc  # type: ignore[misc]


async def _fetch_all_provider_a(symbols: list[str], api_key: str) -> list[NormalizedEvent]:
    async def do_fetch():
        async with ProviderA(api_key=api_key) as provider:
            raw_events = await provider.fetch_events(symbols)
        results = []
        for raw in raw_events:
            normalized = normalize_provider_a(raw)
            if normalized is not None:
                results.append(normalized)
        return results

    return await _with_retry(do_fetch)


async def _fetch_all_provider_b(symbols: list[str], api_key: str, settings: Settings) -> list[NormalizedEvent]:
    results: list[NormalizedEvent] = []
    cursor: str | None = None
    seen_cursors: set[str] = set()
    pages_fetched = 0

    async with ProviderB(api_key=api_key) as provider:
        while True:
            if pages_fetched >= settings.provider_b_max_pages:
                logger.warning("Provider B: pagination limit (%d pages) reached", settings.provider_b_max_pages)
                break

            async def do_page(c=cursor):
                return await provider.fetch_events(symbols, cursor=c, page_size=settings.provider_b_page_size)

            try:
                response = await _with_retry(do_page)
            except Exception as exc:
                logger.error("Provider B: failed to fetch page %d: %s", pages_fetched, exc)
                break

            for raw in response["events"]:
                normalized = normalize_provider_b(raw)
                if normalized is not None:
                    results.append(normalized)

            pages_fetched += 1
            pagination = response["pagination"]

            if not pagination.get("has_next"):
                break

            next_cursor = pagination.get("next_cursor")
            if not next_cursor or next_cursor in seen_cursors:
                logger.warning("Provider B: stuck cursor or missing next_cursor, stopping pagination")
                break

            seen_cursors.add(next_cursor)
            cursor = next_cursor

    return results


def _dedup_events(events: list[NormalizedEvent]) -> list[NormalizedEvent]:
    """
    Deduplicate by (symbol, event_type, event_date).
    Provider B is preferred over Provider A for the same event (more reliable source).
    """
    seen: dict[tuple[str, str, str], NormalizedEvent] = {}
    for evt in events:
        key = (evt.symbol, evt.event_type, str(evt.event_date))
        existing = seen.get(key)
        if existing is None or evt.source == "provider_b":
            seen[key] = evt
    return list(seen.values())


async def _upsert_events(
    session: AsyncSession, events: list[NormalizedEvent]
) -> tuple[int, int]:
    """Bulk upsert events. Returns (created, updated) counts."""
    if not events:
        return 0, 0

    created = 0
    updated = 0

    for i in range(0, len(events), BATCH_SIZE):
        batch = events[i : i + BATCH_SIZE]
        now = datetime.utcnow()

        values = [
            {
                "id": uuid.uuid4(),
                "symbol": evt.symbol,
                "event_type": evt.event_type,
                "event_date": evt.event_date,
                "title": evt.title,
                "details": evt.details,
                "source": evt.source,
                "created_at": now,
                "updated_at": now,
            }
            for evt in batch
        ]

        stmt = insert(MarketEvent).values(values)
        stmt = stmt.on_conflict_do_update(
            constraint="uq_event_symbol_type_date",
            set_={
                "title": stmt.excluded.title,
                "details": stmt.excluded.details,
                "source": stmt.excluded.source,
                "updated_at": stmt.excluded.updated_at,
            },
        ).returning(text("xmax"))

        result = await session.execute(stmt)
        rows = result.fetchall()

        for row in rows:
            xmax = row[0]
            if xmax == 0:
                created += 1
            else:
                updated += 1

    await session.commit()
    return created, updated


async def run_sync(
    request: SyncRequest,
    db: AsyncSession,
    cache: RedisCache,
    settings: Settings,
) -> SyncResponse:
    symbols_to_sync: list[str] = []
    symbols_skipped: list[str] = []
    errors: list[str] = []

    for symbol in request.symbols:
        if not request.force:
            last_sync = await cache.get_last_sync(symbol)
            if last_sync is not None:
                elapsed = time.time() - last_sync
                if elapsed < settings.sync_cooldown_seconds:
                    symbols_skipped.append(symbol)
                    continue
        symbols_to_sync.append(symbol)

    if not symbols_to_sync:
        return SyncResponse(
            status="completed",
            symbols_synced=[],
            symbols_skipped=symbols_skipped,
            events_created=0,
            events_updated=0,
            errors=[],
        )

    a_events: list[NormalizedEvent] = []
    b_events: list[NormalizedEvent] = []

    async def fetch_a():
        nonlocal a_events
        try:
            a_events = await _fetch_all_provider_a(symbols_to_sync, settings.provider_a_api_key)
        except Exception as exc:
            errors.append(f"Provider A error: {exc}")
            logger.error("Provider A fetch failed: %s", exc)

    async def fetch_b():
        nonlocal b_events
        try:
            b_events = await _fetch_all_provider_b(symbols_to_sync, settings.provider_b_api_key, settings)
        except Exception as exc:
            errors.append(f"Provider B error: {exc}")
            logger.error("Provider B fetch failed: %s", exc)

    await asyncio.gather(fetch_a(), fetch_b())

    all_events = a_events + b_events
    deduped = _dedup_events(all_events)

    events_created, events_updated = await _upsert_events(db, deduped)

    for symbol in symbols_to_sync:
        await cache.set_last_sync(symbol)

    return SyncResponse(
        status="completed",
        symbols_synced=symbols_to_sync,
        symbols_skipped=symbols_skipped,
        events_created=events_created,
        events_updated=events_updated,
        errors=errors,
    )
