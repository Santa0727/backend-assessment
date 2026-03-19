"""
Unit tests for the normalizer module - pure functions, no I/O needed.
"""

from datetime import date

import pytest

from app.services.normalizer import (
    normalize_provider_a,
    normalize_provider_b,
)


# ── Provider A ────────────────────────────────────────────────────────────────

def make_a_event(overrides: dict = {}) -> dict:
    base = {
        "event_id": "pa-AAPL-earnings-202601",
        "ticker": "AAPL",
        "type": "earnings",
        "date": "2026-01-20",
        "title": "AAPL Earnings - Jan 2026",
        "details": {"eps_estimate": 2.5, "fiscal_quarter": "Q1"},
        "metadata": {"source": "provider_a"},
    }
    return {**base, **overrides}


def test_normalize_provider_a_earnings():
    result = normalize_provider_a(make_a_event())
    assert result is not None
    assert result.symbol == "AAPL"
    assert result.event_type == "earnings"
    assert result.event_date == date(2026, 1, 20)
    assert result.details == {"eps_estimate": 2.5, "fiscal_quarter": "Q1"}
    assert result.source == "provider_a"


def test_normalize_provider_a_dividend():
    result = normalize_provider_a(make_a_event({"type": "dividend", "details": {"amount": 0.25}}))
    assert result is not None
    assert result.event_type == "dividend"


def test_normalize_provider_a_split():
    result = normalize_provider_a(make_a_event({"type": "split", "details": {"ratio_from": 4, "ratio_to": 1}}))
    assert result is not None
    assert result.event_type == "split"


def test_normalize_provider_a_unknown_type_returns_none():
    result = normalize_provider_a(make_a_event({"type": "mystery"}))
    assert result is None


def test_normalize_provider_a_missing_details_defaults_to_empty_dict():
    event = make_a_event()
    del event["details"]
    result = normalize_provider_a(event)
    assert result is not None
    assert result.details == {}


def test_normalize_provider_a_none_details_defaults_to_empty_dict():
    result = normalize_provider_a(make_a_event({"details": None}))
    assert result is not None
    assert result.details == {}


def test_normalize_provider_a_invalid_date_returns_none():
    result = normalize_provider_a(make_a_event({"date": "not-a-date"}))
    assert result is None


# ── Provider B ────────────────────────────────────────────────────────────────

def make_b_event(overrides: dict = {}) -> dict:
    base = {
        "id": "pb_MSFT_earnings_release_20260210_1234",
        "instrument": {"symbol": "MSFT", "exchange": "NASDAQ"},
        "event": {
            "category": "earnings_release",
            "scheduled_at": "2026-02-10T14:00:00Z",
            "title": "MSFT - Earnings Release",
            "earnings_data": {"eps_consensus": 3.1, "period": "FY2026Q2"},
        },
        "provider_metadata": {"source": "provider_b", "quality_score": 95},
    }
    # Apply overrides to top level
    result = {**base, **overrides}
    return result


def test_normalize_provider_b_earnings():
    result = normalize_provider_b(make_b_event())
    assert result is not None
    assert result.symbol == "MSFT"
    assert result.event_type == "earnings"
    assert result.event_date == date(2026, 2, 10)
    assert result.details == {"eps_consensus": 3.1, "period": "FY2026Q2"}
    assert result.source == "provider_b"


def test_normalize_provider_b_dividend():
    event = make_b_event()
    event["event"]["category"] = "dividend_payment"
    del event["event"]["earnings_data"]
    event["event"]["dividend_data"] = {"amount_per_share": 0.5, "currency": "USD"}
    result = normalize_provider_b(event)
    assert result is not None
    assert result.event_type == "dividend"
    assert result.details == {"amount_per_share": 0.5, "currency": "USD"}


def test_normalize_provider_b_stock_split():
    event = make_b_event()
    event["event"]["category"] = "stock_split"
    del event["event"]["earnings_data"]
    result = normalize_provider_b(event)
    assert result is not None
    assert result.event_type == "split"


def test_normalize_provider_b_economic():
    event = make_b_event()
    event["event"]["category"] = "economic_indicator"
    del event["event"]["earnings_data"]
    event["event"]["economic_data"] = {"indicator_name": "CPI", "previous_value": 3.1}
    result = normalize_provider_b(event)
    assert result is not None
    assert result.event_type == "economic"
    assert result.details["indicator_name"] == "CPI"


def test_normalize_provider_b_unknown_category_returns_none():
    event = make_b_event()
    event["event"]["category"] = "unknown_thing"
    result = normalize_provider_b(event)
    assert result is None


def test_normalize_provider_b_invalid_date_returns_none():
    event = make_b_event()
    event["event"]["scheduled_at"] = "bad-date"
    result = normalize_provider_b(event)
    assert result is None


def test_normalize_provider_b_no_specific_details_returns_empty_dict():
    event = make_b_event()
    del event["event"]["earnings_data"]
    result = normalize_provider_b(event)
    assert result is not None
    assert result.details == {}
