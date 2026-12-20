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
    assert rep["sources"]["aviasales"]["errors"] == ["x"] and rep["sources"]["aviasales"]["error_count"] == 1
    assert rep["calendar"][0]["price"] == 1500 and rep["offers"][0]["nights"] == 21
    write_json(tmp_path / "d" / "latest.json", rep)
    assert json.loads((tmp_path / "d" / "latest.json").read_text())["offers"][1]["source"] == "ignav"


def test_bags_from_text():
    from flightscan.sources.base import bags_from_text
    assert bags_from_text(["Checked baggage for a fee", "Wi-Fi"])[:2] == (0, None)
    assert bags_from_text(["1 free carry-on", "1st checked bag: 99"])[:2] == (0, 1)
    assert bags_from_text(["2 checked bags included"])[:2] == (2, None)
    assert bags_from_text(["Average legroom (31 in)"]) == (None, None, None)


def test_serpapi_bags_and_calendar():
    payload = {"best_flights": [{"price": 1399, "extensions": ["Checked baggage for a fee"], "flights": [
        {"airline": "Emirates", "departure_airport": {"id": "EZE", "time": "2027-03-10 21:40"},
         "arrival_airport": {"id": "NRT", "time": "2027-03-12 17:05"}}]}]}
    [o] = SerpApiSource().parse(payload, REQ)
    assert (o.bags_checked, o.arrive_time) == (0, "17:05")
    cal = SerpApiSource().parse_calendar({"prices": [
        {"outbound_date": "2027-03-10", "return_date": "2027-03-31", "price": 1300},
        {"outbound_date": "2027-03-11", "return_date": "2027-04-01"}]}, "EZE", "NRT", "USD")
    assert [(c.depart_date, c.price, c.kind, c.nights) for c in cal] == [("2027-03-10", 1300, "calendar", 21)]


def test_ignav_bags_booking_and_calendar():
    payload = {"itineraries": [{"price": {"amount": 1500, "currency": "USD"}, "ignav_id": "abc",
                                "bags": {"checked": 1, "carry_on": 1},
                                "outbound": {"segments": [{"departure_airport": "EZE", "arrival_airport": "NRT",
                                                           "departure_time_local": "2027-03-10T13:05:00",
                                                           "arrival_time_local": "2027-03-12T06:00:00"}]},
                                "inbound": {"segments": [{"departure_time_local": "2027-03-31T10:00:00"}]}}]}
    [o] = IgnavSource().parse(payload, REQ)
    assert (o.bags_checked, o.bags_carry_on, o.ref, o.return_time) == (1, 1, "abc", "10:00")
    IgnavSource.apply_booking_links(o, {"booking_options": [
        {"legs": ["outbound"], "links": [{"provider_name": "Cheap OTA", "url": "x.com", "price": {"amount": 1}}]},
        {"legs": ["outbound", "inbound"], "links": [
            {"provider_name": "Qatar Airways", "fare_name": "Economy Classic", "url": "qatarairways.com/b",
             "price": {"amount": 1510}}]}]})
    assert (o.link, o.book_with, o.fare_name) == ("https://qatarairways.com/b", "Qatar Airways", "Economy Classic")
    cal = IgnavSource().parse_calendar({"dates": [
        {"departure_date": "2027-03-10", "return_date": "2027-03-31", "price": {"amount": 1200}, "status": "priced"},
        {"departure_date": "2027-03-11", "return_date": "2027-04-01", "price": None, "status": "no_price"}]},
        "EZE", "NRT", "USD")
    assert [(c.depart_date, c.price) for c in cal] == [("2027-03-10", 1200)]


def test_calendar_chunks():
    assert TravelpayoutsSource().calendar_chunks(date(2027, 1, 20), date(2027, 3, 5)) == [
        (date(2027, 1, 20), date(2027, 1, 31)), (date(2027, 2, 1), date(2027, 2, 28)), (date(2027, 3, 1), date(2027, 3, 5))]
    chunks = IgnavSource().calendar_chunks(date(2027, 1, 1), date(2027, 3, 1))
    assert chunks[0] == (date(2027, 1, 1), date(2027, 1, 31)) and chunks[-1][1] == date(2027, 3, 1)


def test_anytime_sweep_then_recheck(monkeypatch, tmp_path):
    """No --depart: calendars pick the cheapest dates, then only those dates are searched live."""
    import json
    from flightscan import scan
    from flightscan.sources.base import Source

    searched = []

    class FakeCal(Source):
        name = "ignav"
        calendar_days = 31

        def calendar(self, o, d, a, b, stay, base):
            return [Offer(self.name, 1000 + i * 10 + stay, "USD", o, d, (a + timedelta(i)).isoformat(),
                          (a + timedelta(i + stay)).isoformat(), kind="calendar") for i in range((b - a).days + 1)]

        def search(self, req):
            searched.append((req.depart, req.return_date))
            return [Offer(self.name, 990, "USD", req.origin, req.destination, req.depart.isoformat(),
                          req.return_date.isoformat(), ["Qatar Airways"], 1, bags_checked=2)]

    from datetime import timedelta
    monkeypatch.setitem(scan.ALL_SOURCES, "ignav", FakeCal)
    out = tmp_path / "r.json"
    rc = scan.main(["--to", "NRT", "--sources", "ignav", "--earliest", "2027-03-01", "--latest", "2027-04-15",
                    "--round-trip", "--nights", "14-21", "--recheck", "2", "--json", str(out)])
    assert rc == 0
    assert searched and all(d.isoformat().startswith("2027-03-01") or d.isoformat().startswith("2027-04-01")
                            for d, _ in searched)
    rep = json.loads(out.read_text())
    assert rep["search"]["mode"] == "anytime" and len(rep["calendar"]) == 46
    assert rep["offers"][0]["bags_checked"] == 2 and rep["offers"][0]["nights"] == 14


def test_google_hhmm_handles_short_times():
    from flightscan.sources.google_flights import hhmm
    assert hhmm((7, 5)) == "07:05"
    assert hhmm((7,)) == "07:00"
    assert hhmm(None) is None


def test_pair_trips_cheapest_return_within_30_days():
    from flightscan.split import pair_trips
    o1 = Offer("g", 500, "USD", "EZE", "NRT", "2027-03-15", direction="out")
    o2 = Offer("g", 450, "USD", "EZE", "NRT", "2027-06-01", direction="out")
    b1 = Offer("g", 700, "USD", "NRT", "EZE", "2027-04-12", direction="back")   # 28 days after o1
    b2 = Offer("g", 300, "USD", "KIX", "EZE", "2027-04-20", direction="back")   # 36 days: too late for o1
    b3 = Offer("g", 900, "USD", "HND", "EZE", "2027-06-10", direction="back")
    trips = pair_trips([o1, o2], [b1, b2, b3], 1, 30)
    assert [(t[0].depart_date, t[1].depart_date, t[2]) for t in trips] == [
        ("2027-03-15", "2027-04-12", 1200), ("2027-06-01", "2027-06-10", 1350)]


def test_split_default_searches_both_ways(monkeypatch, tmp_path):
    """Default: one-way calendars both ways, recheck the best pairs live, report the best trip."""
    import json
    from datetime import timedelta
    from flightscan import scan
    from flightscan.sources.base import Source

    searched = []

    class FakeCal(Source):
        name = "ignav"
        calendar_days = 31

        def calendar(self, o, d, a, b, stay, base):
            if stay is not None:   # round-trip calendar
                return [Offer(self.name, 1100 + i, "USD", o, d, (a + timedelta(i)).isoformat(),
                              (a + timedelta(i + stay)).isoformat(), kind="calendar") for i in range((b - a).days + 1)]
            base_price = 500 if o == "EZE" else 700
            return [Offer(self.name, base_price + i, "USD", o, d, (a + timedelta(i)).isoformat(), kind="calendar")
                    for i in range((b - a).days + 1)]

        def search(self, req):
            searched.append((req.origin, req.depart, req.return_date))
            if req.return_date:
                return [Offer(self.name, 1000, "USD", req.origin, req.destination, req.depart.isoformat(),
                              req.return_date.isoformat(), ["Ethiopian"], 2)]
            return [Offer(self.name, 480 if req.origin == "EZE" else 690, "USD", req.origin, req.destination,
                          req.depart.isoformat(), None, ["Ethiopian"], 1, link="https://example.com/x")]

    monkeypatch.setitem(scan.ALL_SOURCES, "ignav", FakeCal)
    out = tmp_path / "r.json"
    rc = scan.main(["--to", "NRT", "--sources", "ignav", "--earliest", "2027-03-01", "--latest", "2027-03-20",
                    "--json", str(out)])
    assert rc == 0
    assert {o for o, _, r in searched if r is None} == {"EZE", "NRT"}   # one-way, both directions
    assert any(r is not None for _, _, r in searched)                   # plus round trips
    rep = json.loads(out.read_text())
    assert rep["search"]["mode"] == "split" and rep["search"]["nights"] == "1-30"
    t = rep["best_trip"]
    assert t["out"]["direction"] == "out" and t["back"]["direction"] == "back" and t["total"] == 480 + 690
    assert t["back"]["depart_date"] > t["out"]["depart_date"]
    assert rep["best_round_trip"]["price"] == 1000 and rep["best_round_trip"]["direction"] == "rt"
    assert min(c["price"] for c in rep["calendar"]) == 1000


def test_cheapest_combos_anchor_on_cheapest_single_flights():
    from flightscan.split import cheapest_combos
    o_cheap = Offer("g", 900, "USD", "EZE", "NRT", "2027-02-06", direction="out")
    o_other = Offer("g", 1000, "USD", "EZE", "HND", "2027-04-20", direction="out")   # 15 days before b_cheap
    o_far = Offer("g", 950, "USD", "EZE", "NRT", "2027-01-01", direction="out")      # 125 days before: outside
    b_in = Offer("g", 800, "USD", "NRT", "EZE", "2027-03-05", direction="back")       # 27 days after o_cheap
    b_late = Offer("g", 500, "USD", "NRT", "EZE", "2027-03-09", direction="back")     # 31 days: outside
    b_cheap = Offer("g", 400, "USD", "KIX", "EZE", "2027-05-05", direction="back")
    c = cheapest_combos([o_cheap, o_other, o_far], [b_in, b_late, b_cheap], 1, 30)
    a, b = c["out_first"], c["back_first"]
    assert (a["out"], a["back"], a["total"], a["stay_days"]) == (o_cheap, b_in, 1700, 27)
    assert (b["out"], b["back"], b["total"], b["stay_days"]) == (o_other, b_cheap, 1400, 15)
    assert c["best"] == "back_first"


def test_cheapest_combos_ties_and_missing_counterpart():
    from flightscan.split import cheapest_combos
    o1 = Offer("g", 900, "USD", "EZE", "NRT", "2027-02-06", direction="out")   # nothing comes back after it
    o2 = Offer("g", 900, "USD", "EZE", "NRT", "2027-06-01", direction="out")
    b = Offer("g", 700, "USD", "NRT", "EZE", "2027-06-04", direction="back")
    c = cheapest_combos([o1, o2], [b], 1, 30)
    assert c["out_first"]["out"] is o2 and c["out_first"]["stay_days"] == 3   # tie broken by cheaper total
    c = cheapest_combos([o1], [b], 1, 30)
    assert c["out_first"]["back"] is None and c["out_first"]["total"] is None
    assert c["back_first"]["out"] is None and c["best"] is None


def test_complete_windows_searches_every_missing_day(monkeypatch):
    from types import SimpleNamespace
    from flightscan import scan
    from flightscan.sources.base import Source

    seen = []

    class Fake(Source):
        name = "google_flights"

        def search(self, req):
            seen.append((req.origin, req.destination, req.depart.isoformat()))
            return []

    args = SimpleNamespace(origin="EZE", destination="NRT,HND", nights="1-3", currency="USD", workers=2,
                           adults=1, cabin="economy", max_stops=None)
    out = Offer("g", 900, "USD", "EZE", "NRT", "2027-02-06", direction="out")
    back = Offer("g", 700, "USD", "NRT", "EZE", "2027-03-10", direction="back")
    searched = {("NRT", "EZE", "2027-02-07")}
    scan.complete_windows(args, [out, back], searched, [Fake()], {}, log=lambda *a: None)
    want_back = {(a, "EZE", d) for a in ("NRT", "HND") for d in ("2027-02-07", "2027-02-08", "2027-02-09")}
    want_out = {("EZE", a, d) for a in ("NRT", "HND") for d in ("2027-03-09", "2027-03-08", "2027-03-07")}
    assert set(seen) == (want_back - {("NRT", "EZE", "2027-02-07")}) | want_out


def test_merge_keeps_earlier_scans_unless_searched_again(tmp_path):
    import json
    from datetime import date
    from flightscan.history import load_previous, merge_offers
    old_file = tmp_path / "latest.json"
    old_rt = Offer("google_flights", 1886, "USD", "EZE", "NRT", "2027-02-18", "2027-03-07", ["Ethiopian"])
    old_ow = Offer("google_flights", 1500, "USD", "EZE", "NRT", "2027-02-06", direction="out")
    past = Offer("google_flights", 100, "USD", "EZE", "NRT", "2026-01-01", direction="out")
    old_file.write_text(json.dumps({"generated_at": "2026-12-20T13:06:23+00:00", "sample": False,
                                    "offers": [o.to_dict() for o in (old_rt, old_ow, past)]}))
    old = load_previous(old_file)
    new = [Offer("google_flights", 1349, "USD", "EZE", "NRT", "2027-02-06", direction="out")]
    merged = merge_offers(new, old, {"EZE"}, "2026-12-20T13:32:31+00:00", max_age_days=3650, today=date(2026, 12, 20))
    assert [(o.price, o.direction, o.scanned_at[11:16]) for o in merged] == [(1349, "out", "13:32"), (1886, "rt", "13:06")]
    sample = tmp_path / "sample.json"
    sample.write_text(json.dumps({"sample": True, "offers": [old_rt.to_dict()]}))
    assert load_previous(sample) == []
