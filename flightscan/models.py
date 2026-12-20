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
    link: str | None = None           # where to book or see this fare
    note: str | None = None           # e.g. "cached" price
    arrive_time: str | None = None    # local HH:MM at the destination, if known
    return_time: str | None = None    # local HH:MM of the return flight, if known
    bags_checked: int | None = None   # checked bags included per adult (None = unknown)
    bags_carry_on: int | None = None  # carry-on bags included per adult (None = unknown)
    bags_note: str | None = None      # baggage text from the source, e.g. "Checked baggage for a fee"
    book_with: str | None = None      # seller behind `link`, e.g. "Qatar Airways"
    fare_name: str | None = None      # e.g. "Economy Classic"
    direction: str | None = None      # one-way trips: "out" (home to destination) or "back"
    kind: str = "flight"              # "flight" = an itinerary; "calendar" = a price for a date pair only
    scanned_at: str | None = None     # when the scan that found this price ran (ISO time)
    ref: str | None = None            # source-specific id, e.g. Ignav's ignav_id (not exported)

    @property
    def airline_label(self) -> str:
        return ", ".join(dict.fromkeys(a for a in self.airlines if a)) or "?"

    @property
    def nights(self) -> int | None:
        if not self.return_date:
            return None
        return (date.fromisoformat(self.return_date) - date.fromisoformat(self.depart_date)).days

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("ref")
        d["airlines"] = self.airline_label
        d["nights"] = self.nights
        return d


OFFER_FIELDS = None


def offer_from_dict(d: dict) -> Offer:
    """Rebuild an Offer from the website JSON (to_dict output)."""
    global OFFER_FIELDS
    if OFFER_FIELDS is None:
        from dataclasses import fields
        OFFER_FIELDS = {f.name for f in fields(Offer)} - {"ref"}
    kw = {k: v for k, v in d.items() if k in OFFER_FIELDS}
    a = kw.get("airlines")
    kw["airlines"] = [x.strip() for x in a.split(",")] if isinstance(a, str) and a != "?" else (a if isinstance(a, list) else [])
    return Offer(**kw)


class SourceUnavailable(Exception):
    """Raised when a source cannot run (missing API key or library)."""
