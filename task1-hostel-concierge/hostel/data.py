"""Mock data access. Only the MCP server process uses Store; the agents never read files directly."""
import json
import os
from datetime import datetime, time
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def load_json(name: str) -> dict:
    return json.loads((DATA_DIR / name).read_text(encoding="utf-8"))


def now() -> datetime:
    """Current time. Uses the HOSTEL_NOW env variable (ISO datetime) if set, otherwise the system clock."""
    override = os.getenv("HOSTEL_NOW")
    return datetime.fromisoformat(override) if override else datetime.now()


def today():
    return now().date()


def kitchen_status(at: datetime | None = None) -> dict:
    at = at or now()
    meals = load_json("kitchen_hours.json")["meals"]
    current = None
    for m in meals:
        if time.fromisoformat(m["open"]) <= at.time() < time.fromisoformat(m["close"]):
            current = m["meal"]
            break
    return {
        "open": current is not None,
        "current_meal": current,
        "time": at.strftime("%H:%M"),
        "hours": [f"{m['meal']}: {m['open']}-{m['close']}" for m in meals],
    }


class Store:
    """In-memory copy of the mock data, owned by the MCP server process."""

    def __init__(self):
        self.guests = load_json("guests.json")["guests"]
        self.menu = load_json("menu.json")["items"]
        self.orders: list[dict] = []

    def guest(self, guest_id: str):
        return next((g for g in self.guests if g["id"] == guest_id), None)

    def menu_item(self, item_id: str):
        return next((i for i in self.menu if i["id"] == item_id), None)
