from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import date


@dataclass(frozen=True)
class SearchRequest:
    origin: str               # IATA airport or city code, e.g. EZE
    destination: str          # IATA airport or city code, e.g. NRT
    depart: date
    return_date: date | None  # None = one-way
    adults: int = 1
    cabin: str = "economy"    # economy / premium-economy / business / first
    currency: str = "USD"
    max_stops: int | None = None

    @property
    def round_trip(self) -> bool:
        return self.return_date is not None


@dataclass
class Offer:
    """One priced itinerary, normalized so offers from any source compare directly."""
    source: str
    price: float
    currency: str
    origin: str
    destination: str
    depart_date: str                  # YYYY-MM-DD (outbound)
    return_date: str | None = None
    airlines: list[str] = field(default_factory=list)
    stops: int | None = None          # outbound stops
    duration_min: int | None = None   # outbound duration
    depart_time: str | None = None    # local HH:MM if known
    link: str | None = None
    note: str | None = None           # e.g. "cached price"

    @property
    def airline_label(self) -> str:
        return ", ".join(dict.fromkeys(a for a in self.airlines if a)) or "?"

    def to_dict(self) -> dict:
        d = asdict(self)
        d["airlines"] = self.airline_label
        return d


class SourceUnavailable(Exception):
    """Raised when a source cannot run (missing API key or library)."""
