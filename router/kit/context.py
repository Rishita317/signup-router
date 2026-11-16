from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

KIT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = KIT_ROOT / "data"
OUT_DIR = KIT_ROOT / "out"
CATALOG_PATH = KIT_ROOT / "CATALOG.md"

# The snapshot's fixed "today" and "now" (UTC). Never use the system clock for business dates.
REFERENCE_DATE = date(2026, 4, 15)
REFERENCE_TIME = datetime(2026, 4, 15, 7, 0)

DEFAULT_USER = "Marcus Reyes"
DEFAULT_CHANNEL = "#gtm-ops"
BOT_NAME = "signup-router"

# out/routing.csv: one row per signup. These columns are required; any others are kept.
ROUTING_COLUMNS = ["signup_id", "action", "owner", "priority", "reason"]
ROUTING_ACTIONS = ["work", "hold", "self_serve", "do_not_contact"]


@dataclass
class Message:
    text: str
    user: str = DEFAULT_USER
    channel: str = DEFAULT_CHANNEL
    history: list[dict] = field(default_factory=list)
    thread_id: str = ""


@dataclass
class Reply:
    text: str


@dataclass
class Context:
    db: Any
    catalog: str
    today: date
    now: datetime
    state: dict


class Trace:
    """What a single turn did: the queries it ran and what it printed. Shown under each reply."""

    def __init__(self) -> None:
        self.queries: list[dict] = []

    def as_dict(self) -> dict:
        return {"queries": self.queries}


def read_catalog() -> str:
    return CATALOG_PATH.read_text(encoding="utf-8") if CATALOG_PATH.exists() else ""
