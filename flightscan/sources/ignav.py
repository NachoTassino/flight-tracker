"""Ignav fare API. Live results. First 1,000 requests free, then $2 per 1,000."""
from __future__ import annotations

from ..models import Offer, SearchRequest
from .base import TIMEOUT, Source, count_stops

BASE = "https://ignav.com/api/fares"


class IgnavSource(Source):
    name = "ignav"
    env_key = "IGNAV_API_KEY"
    signup_url = "https://ignav.com"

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
        url = f"{BASE}/{'round-trip' if req.round_trip else 'one-way'}"
        r = self.session.post(url, json=body, headers={"X-Api-Key": self.key}, timeout=TIMEOUT)
        r.raise_for_status()
        return self.parse(r.json(), req)

    def parse(self, payload: dict, req: SearchRequest) -> list[Offer]:
        out = []
        for it in payload.get("itineraries") or []:
            price = it.get("price") or {}
            if price.get("amount") is None:
                continue
            leg = it.get("outbound") or {}
            segs = leg.get("segments") or []
            first = segs[0] if segs else {}
            dep = first.get("departure_time_local") or ""
            airlines = [s.get("operating_carrier_name") or s.get("marketing_carrier_code", "") for s in segs]
            out.append(Offer(
                source=self.name,
                price=float(price["amount"]),
                currency=(price.get("currency") or req.currency).upper(),
                origin=first.get("departure_airport") or req.origin,
                destination=(segs[-1].get("arrival_airport") if segs else None) or req.destination,
                depart_date=req.depart.isoformat(),
                return_date=req.return_date.isoformat() if req.return_date else None,
                airlines=airlines or [leg.get("carrier", "")],
                stops=count_stops(segs),
                duration_min=leg.get("duration_minutes"),
                depart_time=dep[11:16] or None,
                note=f"ignav_id={it['ignav_id']}" if it.get("ignav_id") else None,
            ))
        return out
