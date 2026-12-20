"""Google Flights via SerpApi. Live results. Free plan: 250 searches/month.

Also offers a price calendar (engine google_flights_calendar): one call prices every
departure date in a range for one trip length.
"""
from __future__ import annotations

from datetime import date

from ..models import Offer, SearchRequest
from .base import TIMEOUT, Source, bags_from_text, count_stops

URL = "https://serpapi.com/search.json"
CABINS = {"economy": 1, "premium-economy": 2, "business": 3, "first": 4}


class SerpApiSource(Source):
    name = "serpapi_google"
    env_key = "SERPAPI_KEY"
    signup_url = "https://serpapi.com/users/sign_up"
    # Assumption: SerpApi's default calendar range is today to the end of next month, so we ask
    # for at most 60 days per call.
    calendar_days = 60

    def _get(self, params: dict) -> dict:
        r = self.session.get(URL, params={**params, "api_key": self.key}, timeout=TIMEOUT)
        r.raise_for_status()
        payload = r.json()
        if payload.get("error"):
            raise RuntimeError(payload["error"])
        return payload

    def search(self, req: SearchRequest) -> list[Offer]:
        params = {
            "engine": "google_flights",
            "departure_id": req.origin,
            "arrival_id": req.destination,
            "outbound_date": req.depart.isoformat(),
            "type": 1 if req.round_trip else 2,
            "currency": req.currency,
            "hl": "en",
            "adults": req.adults,
            "travel_class": CABINS.get(req.cabin, 1),
        }
        if req.return_date:
            params["return_date"] = req.return_date.isoformat()
        if req.max_stops is not None:
            params["stops"] = min(req.max_stops + 1, 3)  # 1=nonstop, 2=<=1 stop, 3=<=2 stops
        return self.parse(self._get(params), req)

    def parse(self, payload: dict, req: SearchRequest) -> list[Offer]:
        if payload.get("error"):
            raise RuntimeError(payload["error"])
        link = (payload.get("search_metadata") or {}).get("google_flights_url")
        out = []
        for it in (payload.get("best_flights") or []) + (payload.get("other_flights") or []):
            if not it.get("price"):
                continue
            segs = it.get("flights") or []
            first = segs[0] if segs else {}
            last = segs[-1] if segs else {}
            dep_t = (first.get("departure_airport") or {}).get("time", "")  # "2027-03-10 13:05"
            arr_t = (last.get("arrival_airport") or {}).get("time", "")
            texts = list(it.get("extensions") or [])
            for s in segs:
                texts += s.get("extensions") or []
            checked, carry, note = bags_from_text(texts)
            out.append(Offer(
                source=self.name,
                price=float(it["price"]),
                currency=req.currency,
                origin=(first.get("departure_airport") or {}).get("id", req.origin),
                destination=(last.get("arrival_airport") or {}).get("id") or req.destination,
                depart_date=req.depart.isoformat(),
                return_date=req.return_date.isoformat() if req.return_date else None,
                airlines=[s.get("airline", "") for s in segs],
                stops=count_stops(segs),
                duration_min=it.get("total_duration"),
                depart_time=dep_t[11:16] or None,
                arrive_time=arr_t[11:16] or None,
                link=link,
                book_with="Google Flights" if link else None,
                bags_checked=checked, bags_carry_on=carry, bags_note=note,
            ))
        return out

    def calendar(self, origin: str, destination: str, start: date, end: date,
                 stay: int | None, base: SearchRequest) -> list[Offer]:
        params = {
            "engine": "google_flights_calendar",
            "departure_id": origin,
            "arrival_id": destination,
            "date_range_start": start.isoformat(),
            "date_range_end": end.isoformat(),
            "type": 1 if stay is not None else 2,
            "currency": base.currency,
            "hl": "en",
            "adults": base.adults,
            "travel_class": CABINS.get(base.cabin, 1),
        }
        if stay is not None:
            params["round_trip_days"] = stay
        return self.parse_calendar(self._get(params), origin, destination, base.currency)

    def parse_calendar(self, payload: dict, origin: str, destination: str, currency: str) -> list[Offer]:
        out = []
        for p in payload.get("prices") or []:
            if not p.get("price") or not p.get("outbound_date"):
                continue
            out.append(Offer(
                source=self.name, price=float(p["price"]), currency=currency,
                origin=origin, destination=destination,
                depart_date=p["outbound_date"], return_date=p.get("return_date"),
                kind="calendar",
            ))
        return out
