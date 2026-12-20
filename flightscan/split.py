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


def _cheapest_in_window(pool: list[Offer], anchor: str, lo: int, hi: int, sign: int, currency: str) -> Offer | None:
    """Cheapest flight in `pool` leaving lo..hi days after (sign=+1) or before (sign=-1) `anchor`."""
    d = date.fromisoformat(anchor)
    best = None
    for f in pool:
        gap = (date.fromisoformat(f.depart_date) - d).days * sign
        if lo <= gap <= hi and f.currency == currency and (best is None or f.price < best.price):
            best = f
    return best


def cheapest_combos(outs: list[Offer], backs: list[Offer], lo: int = 1, hi: int = 30) -> dict:
    """The two trips built from the cheapest single flights.

    out_first:  the cheapest one-way outbound on any date, plus the cheapest return lo..hi days after it.
    back_first: the cheapest one-way return on any date, plus the cheapest outbound lo..hi days before it.
    When several flights tie for cheapest, the one with the cheaper counterpart wins.
    `best` names whichever of the two has the lower total.
    """
    def build(anchors: list[Offer], pool: list[Offer], sign: int) -> dict | None:
        if not anchors:
            return None
        low = min(a.price for a in anchors)
        options = []
        for a in [a for a in anchors if a.price == low]:
            other = _cheapest_in_window(pool, a.depart_date, lo, hi, sign, a.currency)
            out, back = (a, other) if sign > 0 else (other, a)
            total = a.price + other.price if other else None
            stay = ((date.fromisoformat(back.depart_date) - date.fromisoformat(out.depart_date)).days
                    if other else None)
            options.append({"out": out, "back": back, "total": total, "stay_days": stay})
        options.sort(key=lambda c: (c["total"] is None, c["total"] or 0, (c["out"] or c["back"]).depart_date))
        return options[0]

    combos = {"out_first": build(outs, backs, +1), "back_first": build(backs, outs, -1), "best": None,
              "window_days": [lo, hi]}
    priced = [k for k in ("out_first", "back_first") if combos[k] and combos[k]["total"] is not None]
    if priced:
        combos["best"] = min(priced, key=lambda k: combos[k]["total"])
    return combos


def combos_to_dict(combos: dict) -> dict:
    out = dict(combos)
    for k in ("out_first", "back_first"):
        c = combos.get(k)
        if c:
            out[k] = {**c, "out": c["out"].to_dict() if c["out"] else None,
                      "back": c["back"].to_dict() if c["back"] else None}
    return out


def missing_window_days(anchor: Offer, have: set[tuple[str, str, str]], routes: list[tuple[str, str]],
                        lo: int, hi: int, sign: int, last_day: date | None = None) -> list[tuple[str, str, date]]:
    """Every (origin, destination, day) in the anchor's window that has not been searched yet."""
    d = date.fromisoformat(anchor.depart_date)
    todo = []
    for k in range(lo, hi + 1):
        day = d + timedelta(days=k * sign)
        if day <= date.today() or (last_day and day > last_day):
            continue
        for a, b in routes:
            if (a, b, day.isoformat()) not in have:
                todo.append((a, b, day))
    return todo
