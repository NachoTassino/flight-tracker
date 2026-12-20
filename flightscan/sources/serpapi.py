"""Google Flights via SerpApi. Live results. Free plan: 250 searches/month."""
from __future__ import annotations

from ..models import Offer, SearchRequest
from .base import TIMEOUT, Source, count_stops

URL = "https://serpapi.com/search.json"
CABINS = {"economy": 1, "premium-economy": 2, "business": 3, "first": 4}


class SerpApiSource(Source):
    name = "serpapi_google"
    env_key = "SERPAPI_KEY"
    signup_url = "https://serpapi.com/users/sign_up"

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
            "api_key": self.key,
        }
        if req.return_date:
            params["return_date"] = req.return_date.isoformat()
        if req.max_stops is not None:
            params["stops"] = min(req.max_stops + 1, 3)  # 1=nonstop, 2=<=1 stop, 3=<=2 stops
        r = self.session.get(URL, params=params, timeout=TIMEOUT)
        r.raise_for_status()
        return self.parse(r.json(), req)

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
            dep_t = (first.get("departure_airport") or {}).get("time", "")  # "2027-03-10 13:05"
            out.append(Offer(
                source=self.name,
                price=float(it["price"]),
                currency=req.currency,
                origin=(first.get("departure_airport") or {}).get("id", req.origin),
                destination=((segs[-1].get("arrival_airport") or {}).get("id") if segs else None) or req.destination,
                depart_date=req.depart.isoformat(),
                return_date=req.return_date.isoformat() if req.return_date else None,
                airlines=[s.get("airline", "") for s in segs],
                stops=count_stops(segs),
                duration_min=it.get("total_duration"),
                depart_time=dep_t[11:16] or None,
                link=link,
            ))
        return out
