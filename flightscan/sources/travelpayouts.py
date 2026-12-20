"""Aviasales prices via the Travelpayouts Data API. Free token.

Prices are CACHED from searches other Aviasales users made in the last few days,
so they are a good signal but not a live quote. Missing routes/dates are common.
"""
from __future__ import annotations

from ..models import Offer, SearchRequest
from .base import TIMEOUT, Source, count_stops

URL = "https://api.travelpayouts.com/aviasales/v3/prices_for_dates"


class TravelpayoutsSource(Source):
    name = "aviasales"
    env_key = "TRAVELPAYOUTS_TOKEN"
    signup_url = "https://www.travelpayouts.com (Profile > API token)"

    def search(self, req: SearchRequest) -> list[Offer]:
        params = {
            "origin": req.origin,
            "destination": req.destination,
            "departure_at": req.depart.isoformat(),
            "one_way": "false" if req.round_trip else "true",
            "currency": req.currency.lower(),
            "sorting": "price",
            "limit": 100,
        }
        if req.return_date:
            params["return_at"] = req.return_date.isoformat()
        if req.max_stops == 0:
            params["direct"] = "true"
        r = self.session.get(URL, params=params, headers={"X-Access-Token": self.key}, timeout=TIMEOUT)
        r.raise_for_status()
        return self.parse(r.json(), req)

    def parse(self, payload: dict, req: SearchRequest) -> list[Offer]:
        if not payload.get("success", True):
            raise RuntimeError(payload.get("error") or "Travelpayouts error")
        cur = (payload.get("currency") or req.currency).upper()
        out = []
        for t in payload.get("data") or []:
            stops = t.get("transfers")
            if req.max_stops is not None and stops is not None and stops > req.max_stops:
                continue
            dep = t.get("departure_at") or ""
            ret = t.get("return_at") or None
            out.append(Offer(
                source=self.name,
                price=float(t["price"]),
                currency=cur,
                origin=t.get("origin_airport") or t.get("origin") or req.origin,
                destination=t.get("destination_airport") or t.get("destination") or req.destination,
                depart_date=dep[:10],
                return_date=ret[:10] if ret else None,
                airlines=[t.get("airline", "")],
                stops=stops,
                duration_min=t.get("duration_to") or t.get("duration"),
                depart_time=dep[11:16] or None,
                link=("https://www.aviasales.com" + t["link"]) if t.get("link") else None,
                note="cached",
            ))
        return out
