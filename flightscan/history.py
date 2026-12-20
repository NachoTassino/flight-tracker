"""Keep earlier real scan results instead of overwriting them.

Each scan only covers what it searched, and Google blocks some searches, so a new scan can miss a
fare an earlier scan found (for example a cheaper round-trip ticket). When publishing, offers from
the previous results file are kept unless the new scan searched the same thing again:
same direction, airports, departure date and (for round trips) return date. A new price for that
search always replaces the old one. Past departures and prices older than `max_age_days` are dropped.
Every offer keeps `scanned_at`, so the page can show how old a price is.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from .models import Offer, offer_from_dict


def search_key(o: Offer) -> tuple:
    return (o.direction or ("rt" if o.return_date else "ow"), o.origin, o.destination, o.depart_date, o.return_date)


def set_direction(o: Offer, home: set[str]) -> Offer:
    if not o.direction:
        o.direction = "rt" if o.return_date else ("out" if o.origin in home else "back")
    return o


def load_previous(path: Path) -> list[Offer]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, dict) or data.get("sample"):
        return []   # never carry example data forward
    when = data.get("generated_at")
    out = []
    for d in data.get("offers") or []:
        if not isinstance(d, dict) or not isinstance(d.get("price"), (int, float)) or d.get("kind", "flight") != "flight":
            continue
        try:
            o = offer_from_dict(d)
        except TypeError:
            continue
        o.scanned_at = o.scanned_at or when
        out.append(o)
    return out


def merge_offers(new: list[Offer], old: list[Offer], home: set[str], scanned_at: str,
                 max_age_days: int = 7, today: date | None = None) -> list[Offer]:
    """New offers plus old ones for searches the new scan did not cover. Cheapest first."""
    today = today or date.today()
    cutoff = datetime.now(timezone.utc) - timedelta(days=max_age_days)
    for o in new:
        o.scanned_at = o.scanned_at or scanned_at
        set_direction(o, home)
    covered = {search_key(o) for o in new}
    kept = []
    for o in old:
        set_direction(o, home)
        if search_key(o) in covered or o.depart_date <= today.isoformat():
            continue
        try:
            if o.scanned_at and datetime.fromisoformat(o.scanned_at) < cutoff:
                continue
        except ValueError:
            pass
        kept.append(o)
    return sorted(new + kept, key=lambda o: o.price)
