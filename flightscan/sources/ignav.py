"""Ignav fare API. Live results. First 1,000 requests free, then $2 per 1,000.

Gives baggage allowances, direct airline booking links (booking-links endpoint) and a
cheapest-dates calendar (31 departure days per call).
"""
from __future__ import annotations

from datetime import date

from ..models import Offer, SearchRequest
from .base import TIMEOUT, Source, count_stops

BASE = "https://ignav.com/api/fares"


class IgnavSource(Source):
    name = "ignav"
    env_key = "IGNAV_API_KEY"
    signup_url = "https://ignav.com"
    calendar_days = 31

    def _post(self, path: str, body: dict) -> dict:
        r = self.session.post(f"{BASE}/{path}", json=body, headers={"X-Api-Key": self.key}, timeout=TIMEOUT)
        r.raise_for_status()
        return r.json()

    def search(self, req: SearchRequest) -> list[Offer]:
        body = {
            "origin": req.origin,
            "destination": req.destination,
            "departure_date": req.depart.isoformat(),
            "adults": req.adults,
            "cabin_class": req.cabin.replace("-", "_"),
        }
        if req.return_date:
            body["return_date"] = req.return_date.isoformat()
        if req.max_stops is not None:
            body["max_stops"] = req.max_stops
        return self.parse(self._post("round-trip" if req.round_trip else "one-way", body), req)

    def parse(self, payload: dict, req: SearchRequest) -> list[Offer]:
        out = []
        for it in payload.get("itineraries") or []:
            price = it.get("price") or {}
            if price.get("amount") is None:
                continue
            leg = it.get("outbound") or {}
            back = it.get("inbound") or {}
            segs = leg.get("segments") or []
            bsegs = back.get("segments") or []
            first = segs[0] if segs else {}
            last = segs[-1] if segs else {}
            dep = first.get("departure_time_local") or ""
            arr = last.get("arrival_time_local") or ""
            ret = (bsegs[0].get("departure_time_local") if bsegs else "") or ""
            airlines = [s.get("operating_carrier_name") or s.get("marketing_carrier_code", "") for s in segs]
            bags = it.get("bags") or {}
            out.append(Offer(
                source=self.name,
                price=float(price["amount"]),
                currency=(price.get("currency") or req.currency).upper(),
                origin=first.get("departure_airport") or req.origin,
                destination=last.get("arrival_airport") or req.destination,
                depart_date=req.depart.isoformat(),
                return_date=req.return_date.isoformat() if req.return_date else None,
                airlines=airlines or [leg.get("carrier", "")],
                stops=count_stops(segs),
                duration_min=leg.get("duration_minutes"),
                depart_time=dep[11:16] or None,
                arrive_time=arr[11:16] or None,
                return_time=ret[11:16] or None,
                bags_checked=bags.get("checked"),
                bags_carry_on=bags.get("carry_on"),
                ref=it.get("ignav_id"),
            ))
        return out

    def calendar(self, origin: str, destination: str, start: date, end: date,
                 stay: int | None, base: SearchRequest) -> list[Offer]:
        body = {
            "origin": origin, "destination": destination,
            "departure_date_range": {"start": start.isoformat(), "end": end.isoformat()},
            "adults": base.adults, "cabin_class": base.cabin.replace("-", "_"),
            "stay_days": stay,
        }
        if base.max_stops is not None:
            body["max_stops"] = base.max_stops
        return self.parse_calendar(self._post("cheapest-dates", body), origin, destination, base.currency)

    def parse_calendar(self, payload: dict, origin: str, destination: str, currency: str) -> list[Offer]:
        out = []
        for d in payload.get("dates") or []:
            price = d.get("price") or {}
            if d.get("status") != "priced" or price.get("amount") is None:
                continue
            out.append(Offer(
                source=self.name, price=float(price["amount"]),
                currency=(price.get("currency") or currency).upper(),
                origin=payload.get("origin") or origin, destination=payload.get("destination") or destination,
                depart_date=d["departure_date"], return_date=d.get("return_date"), kind="calendar",
            ))
        return out

    def add_booking_links(self, offers: list[Offer], limit: int) -> None:
        done = 0
        for o in offers:
            if done >= limit:
                break
            if o.source != self.name or not o.ref:
                continue
            done += 1
            try:
                self.apply_booking_links(o, self._post("booking-links", {"ignav_id": o.ref}))
            except Exception:
                pass  # keep the offer without a direct link

    @staticmethod
    def apply_booking_links(o: Offer, payload: dict) -> None:
        """Use the cheapest link of a single-purchase option (covers the whole trip)."""
        best = None
        for opt in payload.get("booking_options") or []:
            legs = opt.get("legs") or []
            if o.return_date and legs and set(legs) != {"outbound", "inbound"}:
                continue  # separate tickets: skip
            for link in opt.get("links") or []:
                url = link.get("url") or ""
                if not url:
                    continue
                if not url.startswith("http"):
                    url = "https://" + url
                amount = (link.get("price") or {}).get("amount") or float("inf")
                if best is None or amount < best[0]:
                    best = (amount, url, link)
        if best:
            _, url, link = best
            o.link = url
            o.book_with = link.get("provider_name")
            o.fare_name = link.get("fare_name")
