from datetime import date
from types import SimpleNamespace as NS

from flightscan.models import SearchRequest, Offer
from flightscan.scan import confirm, dedupe, expand
from flightscan.sources import TravelpayoutsSource, SerpApiSource, IgnavSource, GoogleFlightsSource

REQ = SearchRequest("EZE", "NRT", date(2027, 3, 10), date(2027, 3, 31))


def test_travelpayouts_parse():
    payload = {"success": True, "currency": "usd", "data": [{
        "origin": "BUE", "destination": "TYO", "origin_airport": "EZE", "destination_airport": "NRT",
        "price": 1450, "airline": "QR", "flight_number": "1", "departure_at": "2027-03-10T13:05:00-03:00",
        "return_at": "2027-03-31T08:00:00+09:00", "transfers": 1, "duration_to": 1900,
        "link": "/search/EZE1003NRT31031?t=x"}]}
    [o] = TravelpayoutsSource().parse(payload, REQ)
    assert (o.price, o.currency, o.origin, o.destination, o.stops) == (1450, "USD", "EZE", "NRT", 1)
    assert o.depart_time == "13:05" and o.return_date == "2027-03-31"
    assert o.link == "https://www.aviasales.com/search/EZE1003NRT31031?t=x" and o.note == "cached"


def test_serpapi_parse():
    payload = {"search_metadata": {"google_flights_url": "https://g"},
               "best_flights": [{"price": 1399, "total_duration": 1800, "flights": [
                   {"airline": "Emirates", "departure_airport": {"id": "EZE", "time": "2027-03-10 21:40"},
                    "arrival_airport": {"id": "DXB"}},
                   {"airline": "Emirates", "departure_airport": {"id": "DXB"}, "arrival_airport": {"id": "NRT"}}]}],
               "other_flights": [{"flights": []}]}
    [o] = SerpApiSource().parse(payload, REQ)
    assert o.price == 1399 and o.stops == 1 and o.airline_label == "Emirates" and o.depart_time == "21:40"
    assert o.destination == "NRT" and o.link == "https://g"


def test_ignav_parse():
    payload = {"itineraries": [{"price": {"amount": 1510.5, "currency": "USD"}, "ignav_id": "abc",
               "outbound": {"carrier": "AA", "duration_minutes": 1700, "segments": [
                   {"operating_carrier_name": "American", "departure_airport": "EZE",
                    "departure_time_local": "2027-03-10T22:00:00", "arrival_airport": "DFW"},
                   {"operating_carrier_name": "Japan Airlines", "departure_airport": "DFW", "arrival_airport": "HND"}]}}]}
    [o] = IgnavSource().parse(payload, REQ)
    assert o.price == 1510.5 and o.stops == 1 and o.destination == "HND"
    assert o.airline_label == "American, Japan Airlines" and o.depart_time == "22:00"


def test_google_flights_offer():
    ap = lambda c: NS(code=c, name=c)
    seg = lambda a, b, h: NS(from_airport=ap(a), to_airport=ap(b), departure=NS(date=(2027, 3, 10), time=(h, 5)), duration=600)
    f = NS(price=1380, airlines=["Qatar Airways"], flights=[seg("EZE", "DOH", 9), seg("DOH", "NRT", 23)])
    o = GoogleFlightsSource().to_offer(f, REQ)
    assert o.price == 1380 and o.stops == 1 and o.duration_min == 1200 and o.depart_time == "09:05"
    assert GoogleFlightsSource().to_offer(f, SearchRequest("EZE", "NRT", REQ.depart, None, max_stops=0)) is None


def test_expand_and_confirm():
    assert expand("japan") == ["NRT", "HND", "KIX"]
    assert expand("EZE,AEP") == ["EZE", "AEP"]
    mk = lambda s, p: Offer(s, p, "USD", "EZE", "NRT", "2027-03-10", "2027-03-31", ["QR"], 1, depart_time="09:05")
    offers = dedupe([mk("google_flights", 1400), mk("google_flights", 1450), mk("ignav", 1420), mk("aviasales", 1600)])
    assert [o.price for o in offers] == [1400, 1420, 1600]
    assert [c.source for c in confirm(offers[0], offers)] == ["ignav"]


def test_build_report_for_site(tmp_path):
    from flightscan.scan import build_report, write_json
    import json
    args = NS(origin="eze", destination="japan", depart="2027-03-10", return_date="2027-03-31", flex=0,
              adults=1, cabin="economy", currency="usd", max_stops=None)
    a = Offer("google_flights", 1500, "USD", "EZE", "NRT", "2027-03-10", "2027-03-31")
    b = Offer("ignav", 1520, "USD", "EZE", "NRT", "2027-03-10", "2027-03-31")
    rep = build_report(args, ["google_flights", "ignav", "aviasales"], [a, b], {"aviasales": ["x"]})
    assert rep["search"]["origin"] == "EZE" and rep["best"]["price"] == 1500
    assert [c["source"] for c in rep["confirmed_by"]] == ["ignav"]
    assert rep["sources"]["aviasales"] == {"offers": 0, "errors": ["x"], "error_count": 1}
    write_json(tmp_path / "d" / "latest.json", rep)
    assert json.loads((tmp_path / "d" / "latest.json").read_text())["offers"][1]["source"] == "ignav"
