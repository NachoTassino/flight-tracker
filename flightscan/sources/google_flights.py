"""Google Flights, scraped with the open-source `faster-flights` library. No API key.

Unofficial: Google can change its page and break this at any time.
For round trips the outbound list already shows the round-trip total, so we use it.
"""
from __future__ import annotations

from ..models import Offer, SearchRequest, SourceUnavailable
from .base import Source


def hhmm(t) -> str | None:
    """Google sometimes gives (hour,) with no minutes, or nothing at all."""
    t = list(t or [])
    if not t:
        return None
    return f"{t[0]:02d}:{(t[1] if len(t) > 1 else 0):02d}"


class GoogleFlightsSource(Source):
    name = "google_flights"
    signup_url = "pip install faster-flights"

    def check(self) -> None:
        try:
            import fast_flights  # noqa: F401
        except ImportError as e:
            raise SourceUnavailable("pip install faster-flights") from e

    def search(self, req: SearchRequest) -> list[Offer]:
        from fast_flights import FlightQuery, Passengers, create_query, get_flights

        legs = [FlightQuery(date=req.depart.isoformat(), from_airport=req.origin, to_airport=req.destination)]
        if req.round_trip:
            legs.append(FlightQuery(date=req.return_date.isoformat(),
                                    from_airport=req.destination, to_airport=req.origin))
        query = create_query(
            flights=legs,
            trip="round-trip" if req.round_trip else "one-way",
            seat=req.cabin,
            passengers=Passengers(adults=req.adults),
            language="en-US",
            currency=req.currency,
        )
        results = get_flights(query)
        return [o for f in results if (o := self.to_offer(f, req))]

    def to_offer(self, f, req: SearchRequest) -> Offer | None:
        if not getattr(f, "price", None):
            return None
        segs = list(getattr(f, "flights", []) or [])
        dep_time = hhmm(segs[0].departure.time) if segs else None
        arr_time = None
        if segs and getattr(segs[-1], "arrival", None) is not None:
            arr_time = hhmm(segs[-1].arrival.time)
        stops = max(len(segs) - 1, 0) if segs else None
        if req.max_stops is not None and stops is not None and stops > req.max_stops:
            return None
        return Offer(
            source=self.name,
            price=float(f.price),
            currency=req.currency,
            origin=segs[0].from_airport.code if segs else req.origin,
            destination=segs[-1].to_airport.code if segs else req.destination,
            depart_date=req.depart.isoformat(),
            return_date=req.return_date.isoformat() if req.return_date else None,
            airlines=list(f.airlines or []),
            stops=stops,
            duration_min=sum(s.duration for s in segs) or None,
            depart_time=dep_time,
            arrive_time=arr_time,
            link=google_link(req),
            book_with="Google Flights",
        )


def google_link(req: SearchRequest) -> str:
    q = f"Flights from {req.origin} to {req.destination} on {req.depart.isoformat()}"
    if req.return_date:
        q += f" returning {req.return_date.isoformat()}"
    return "https://www.google.com/travel/flights?q=" + q.replace(" ", "+")
