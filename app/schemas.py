import uuid
from datetime import date, datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict


class EventType(str, Enum):
    EARNINGS = "earnings"
    DIVIDEND = "dividend"
    SPLIT = "split"
    ECONOMIC = "economic"


class MarketEventSchema(BaseModel):
    id: uuid.UUID
    symbol: str
    event_type: str
    event_date: date
    title: str
    details: dict[str, Any]
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class EventsResponse(BaseModel):
    data: list[MarketEventSchema]
    total: int
    limit: int
    offset: int
    has_more: bool


class SyncRequest(BaseModel):
    symbols: list[str]
    force: bool = False


class SyncResponse(BaseModel):
    status: str
    symbols_synced: list[str]
    symbols_skipped: list[str]
    events_created: int
    events_updated: int
    errors: list[str]
