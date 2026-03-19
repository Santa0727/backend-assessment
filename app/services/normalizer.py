"""
Normalizes raw provider events into a unified internal format.

Provider A fields: event_id, ticker, type, date, title, details, metadata
Provider B fields: id, instrument.symbol, event.category, event.scheduled_at, event.title,
                   event.earnings_data / event.dividend_data / event.economic_data
"""

import logging
from dataclasses import dataclass
from datetime import date
from typing import Any

logger = logging.getLogger(__name__)

PROVIDER_A_TYPE_MAP: dict[str, str] = {
    "earnings": "earnings",
    "dividend": "dividend",
    "split": "split",
}

PROVIDER_B_TYPE_MAP: dict[str, str] = {
    "earnings_release": "earnings",
    "dividend_payment": "dividend",
    "stock_split": "split",
    "economic_indicator": "economic",
}


@dataclass
class NormalizedEvent:
    symbol: str
    event_type: str
    event_date: date
    title: str
    details: dict[str, Any]
    source: str


def normalize_provider_a(raw: dict[str, Any]) -> NormalizedEvent | None:
    raw_type = raw.get("type", "")
    event_type = PROVIDER_A_TYPE_MAP.get(raw_type)
    if event_type is None:
        logger.warning("Provider A: unknown event type %r, skipping", raw_type)
        return None

    try:
        event_date = date.fromisoformat(raw["date"])
    except (KeyError, ValueError) as exc:
        logger.warning("Provider A: invalid date %r, skipping: %s", raw.get("date"), exc)
        return None

    return NormalizedEvent(
        symbol=raw["ticker"],
        event_type=event_type,
        event_date=event_date,
        title=raw.get("title", ""),
        details=raw.get("details") or {},
        source="provider_a",
    )


def normalize_provider_b(raw: dict[str, Any]) -> NormalizedEvent | None:
    evt = raw.get("event", {})
    category = evt.get("category", "")
    event_type = PROVIDER_B_TYPE_MAP.get(category)
    if event_type is None:
        logger.warning("Provider B: unknown event category %r, skipping", category)
        return None

    scheduled_at = evt.get("scheduled_at", "")
    try:
        event_date = date.fromisoformat(scheduled_at[:10])
    except (ValueError, IndexError) as exc:
        logger.warning("Provider B: invalid scheduled_at %r, skipping: %s", scheduled_at, exc)
        return None

    details: dict[str, Any] = {}
    if "earnings_data" in evt:
        details = evt["earnings_data"]
    elif "dividend_data" in evt:
        details = evt["dividend_data"]
    elif "economic_data" in evt:
        details = evt["economic_data"]

    return NormalizedEvent(
        symbol=raw["instrument"]["symbol"],
        event_type=event_type,
        event_date=event_date,
        title=evt.get("title", ""),
        details=details,
        source="provider_b",
    )
