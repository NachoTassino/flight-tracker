"""Two one-way flights instead of a round trip.

Searches home -> destination and destination -> home as one-way flights, then pairs every
outbound flight with the cheapest return that leaves between --nights MIN and MAX days later
(default 1-30). Often cheaper than a round-trip ticket, and it can mix airlines and airports.
"""
from __future__ import annotations

from datetime import date, timedelta

from .models import Offer


def pair_trips(outs: list[Offer], backs: list[Offer], lo: int, hi: int) -> list[tuple[Offer, Offer, float]]:
    """For each outbound flight, the cheapest return flight lo..hi days later. Cheapest total first."""
    cheapest_back: dict[str, Offer] = {}
    for b in backs:
        if b.depart_date not in cheapest_back or b.price < cheapest_back[b.depart_date].price:
            cheapest_back[b.depart_date] = b
    trips = []
    for o in outs:
        d = date.fromisoformat(o.depart_date)
        best = None
        for k in range(lo, hi + 1):
            b = cheapest_back.get((d + timedelta(days=k)).isoformat())
            if b is not None and b.currency == o.currency and (best is None or b.price < best.price):
                best = b
        if best is not None:
            trips.append((o, best, o.price + best.price))
    trips.sort(key=lambda t: t[2])
    return trips


def trip_calendar(trips: list[tuple[Offer, Offer, float]]) -> list[dict]:
    """Cheapest total per outbound date."""
    best: dict[str, tuple] = {}
    for t in trips:
        d = t[0].depart_date
        if d not in best or t[2] < best[d][2]:
            best[d] = t
    out = []
    for d, (o, b, total) in sorted(best.items()):
        out.append({"depart_date": d, "return_date": b.depart_date,
                    "nights": (date.fromisoformat(b.depart_date) - date.fromisoformat(d)).days,
                    "price": total, "origin": o.origin, "destination": o.destination, "source": o.source})
    return out
