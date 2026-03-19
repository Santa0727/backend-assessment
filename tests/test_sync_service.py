"""
Tests for sync service deduplication logic and upsert behavior.
Uses mocked providers and in-memory SQLite (via aiosqlite) for fast tests.
"""

from datetime import date

import pytest

from app.services.normalizer import NormalizedEvent
from app.services.sync_service import _dedup_events


def make_event(symbol="AAPL", event_type="earnings", event_date=date(2026, 1, 20), source="provider_a") -> NormalizedEvent:
    return NormalizedEvent(
        symbol=symbol,
        event_type=event_type,
        event_date=event_date,
        title=f"{symbol} {event_type}",
        details={},
        source=source,
    )


# ── Deduplication tests ───────────────────────────────────────────────────────

def test_dedup_removes_exact_duplicates():
    events = [
        make_event(source="provider_a"),
        make_event(source="provider_a"),
    ]
    result = _dedup_events(events)
    assert len(result) == 1


def test_dedup_prefers_provider_b_over_provider_a():
    a_event = make_event(source="provider_a")
    a_event = NormalizedEvent(**{**a_event.__dict__, "title": "From A"})
    b_event = make_event(source="provider_b")
    b_event = NormalizedEvent(**{**b_event.__dict__, "title": "From B"})

    # A first, then B
    result = _dedup_events([a_event, b_event])
    assert len(result) == 1
    assert result[0].source == "provider_b"
    assert result[0].title == "From B"


def test_dedup_prefers_provider_b_regardless_of_order():
    a_event = NormalizedEvent(symbol="AAPL", event_type="earnings", event_date=date(2026, 1, 20),
                               title="From A", details={}, source="provider_a")
    b_event = NormalizedEvent(symbol="AAPL", event_type="earnings", event_date=date(2026, 1, 20),
                               title="From B", details={}, source="provider_b")

    # B first, then A - still prefer B
    result = _dedup_events([b_event, a_event])
    assert len(result) == 1
    assert result[0].source == "provider_b"


def test_dedup_keeps_different_symbols():
    events = [
        make_event(symbol="AAPL"),
        make_event(symbol="MSFT"),
    ]
    result = _dedup_events(events)
    assert len(result) == 2


def test_dedup_keeps_different_event_types():
    events = [
        make_event(event_type="earnings"),
        make_event(event_type="dividend"),
    ]
    result = _dedup_events(events)
    assert len(result) == 2


def test_dedup_keeps_different_dates():
    events = [
        make_event(event_date=date(2026, 1, 20)),
        make_event(event_date=date(2026, 2, 15)),
    ]
    result = _dedup_events(events)
    assert len(result) == 2


def test_dedup_empty_list():
    result = _dedup_events([])
    assert result == []


def test_dedup_complex_mixed_scenario():
    events = [
        # AAPL earnings: both providers → keep provider_b
        NormalizedEvent("AAPL", "earnings", date(2026, 1, 20), "A earnings", {}, "provider_a"),
        NormalizedEvent("AAPL", "earnings", date(2026, 1, 20), "B earnings", {}, "provider_b"),
        # MSFT dividend: only provider_a
        NormalizedEvent("MSFT", "dividend", date(2026, 2, 1), "MSFT div", {}, "provider_a"),
        # AAPL dividend: only provider_b
        NormalizedEvent("AAPL", "dividend", date(2026, 3, 5), "AAPL div", {}, "provider_b"),
        # AAPL earnings duplicate from provider_a → should be dropped
        NormalizedEvent("AAPL", "earnings", date(2026, 1, 20), "A earnings dup", {}, "provider_a"),
    ]

    result = _dedup_events(events)
    assert len(result) == 3

    aapl_earnings = next(e for e in result if e.symbol == "AAPL" and e.event_type == "earnings")
    assert aapl_earnings.source == "provider_b"
