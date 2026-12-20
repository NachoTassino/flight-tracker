"""Scan several flight-price sources and find the cheapest flights.

Default: one-way flights both ways (EZE -> Japan and Japan -> EZE) on every departure day for
about 10 months, then each outbound is paired with the cheapest return 1-30 days later.
    python -m flightscan --from EZE --to JAPAN

Round trips instead, any date, 14-21 nights:
    python -m flightscan --from EZE --to JAPAN --round-trip --nights 14-21

Fixed dates:
    python -m flightscan --from EZE --to JAPAN --depart 2027-03-10 --return 2027-03-31 --flex 3
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from .models import Offer, SearchRequest, SourceUnavailable
from .sources import ALL_SOURCES
from .history import load_previous, merge_offers
from .split import cheapest_combos, combos_to_dict, missing_window_days, pair_trips, trip_calendar

# Shortcuts for a whole country/city. Assumption: main international airports only.
ALIASES = {
    "JAPAN": ["NRT", "HND", "KIX"],
    "TYO": ["NRT", "HND"],
    "TOKYO": ["NRT", "HND"],
    "OSA": ["KIX", "ITM"],
    "OSAKA": ["KIX"],
    "BUE": ["EZE", "AEP"],
    "BUENOSAIRES": ["EZE"],
}

# The website a traveler would recognize. Two Google sources are one site, so they never
# "confirm" each other.
SITE = {"google_flights": "Google Flights", "serpapi_google": "Google Flights",
        "aviasales": "Aviasales", "ignav": "Ignav"}

SITE_JSON = Path(__file__).resolve().parent.parent / "docs" / "data" / "latest.json"


def expand(code: str) -> list[str]:
    out: list[str] = []
    for part in code.upper().replace(" ", "").split(","):
        out += ALIASES.get(part, [part])
    return list(dict.fromkeys(out))


def parse_nights(text: str) -> tuple[int, int]:
    lo, _, hi = text.partition("-")
    lo, hi = int(lo), int(hi or lo)
    if lo < 1 or hi < lo:
        raise ValueError("use e.g. --nights 14-21 or --nights 21")
    return lo, hi


def sample_stays(lo: int, hi: int) -> list[int]:
    """Trip lengths to price on calendars that need one: shortest, middle and longest."""
    return sorted({lo, (lo + hi) // 2, hi})


def build_requests(args) -> list[SearchRequest]:
    depart = date.fromisoformat(args.depart)
    ret = date.fromisoformat(args.return_date) if args.return_date else None
    stay = (ret - depart) if ret else None
    reqs = []
    for delta in range(-args.flex, args.flex + 1):
        d = depart + timedelta(days=delta)
        if d < date.today():
            continue
        for o in expand(args.origin):
            for dst in expand(args.destination):
                reqs.append(make_req(args, o, dst, d, (d + stay) if stay is not None else None))
    return reqs


def make_req(args, origin, destination, depart, ret) -> SearchRequest:
    return SearchRequest(origin=origin, destination=destination, depart=depart, return_date=ret,
                         adults=args.adults, cabin=args.cabin, currency=args.currency.upper(),
                         max_stops=args.max_stops)


def load_sources(names: list[str], log=print):
    sources = []
    for name in names:
        src = ALL_SOURCES[name]()
        try:
            src.check()
            sources.append(src)
        except SourceUnavailable as e:
            log(f"  - skipping {name}: {e}")
    return sources


def run_jobs(jobs, workers: int, errors: dict, log=print, failed: list | None = None) -> list[Offer]:
    """jobs: list of (source, label, callable). One failing call never stops the scan.
    Failed jobs are appended to `failed` when given, so they can be retried."""
    offers: list[Offer] = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs, fn_of = {}, {}
        for s, label, fn in jobs:
            f = pool.submit(fn)
            futs[f], fn_of[f] = (s, label), fn
        for f in as_completed(futs):
            s, label = futs[f]
            try:
                offers += f.result()
            except Exception as e:
                errors.setdefault(s.name, []).append(f"{label}: {str(e)[:160]}")
                if failed is not None:
                    failed.append(futs[f] + (fn_of[f],))
    return offers


def run(reqs: list[SearchRequest], sources, errors: dict, workers: int = 6, log=print,
        retries: int = 1, retry_wait: float = 20) -> list[Offer]:
    jobs = [(s, f"{r.origin}-{r.destination} {r.depart}", (lambda s=s, r=r: s.search(r)))
            for s in sources for r in reqs]
    log(f"Running {len(jobs)} searches: {len(sources)} sources x {len(reqs)} route/date combos...")
    failed: list = []
    offers = run_jobs(jobs, workers, errors, log, failed)
    for _ in range(retries):
        if not failed:
            break
        # Google often refuses a burst of requests; a slower second try fills most of those gaps.
        log(f"  retrying {len(failed)} failed searches (slower)...")
        time.sleep(retry_wait)
        again, failed = failed, []
        for s, label, _fn in again:  # forget the first error; a second failure is recorded again
            errs = errors.get(s.name, [])
            for i, e in enumerate(errs):
                if e.startswith(label + ":"):
                    del errs[i]
                    break
            if not errs:
                errors.pop(s.name, None)
        offers += run_jobs(again, max(1, workers // 2), errors, log, failed)
    return offers


def complete_windows(args, offers: list[Offer], searched: set[tuple[str, str, str]], sources, errors: dict,
                     log=print, rounds: int = 3, max_anchors: int = 3) -> list[Offer]:
    """Make sure the cheapest outbound and the cheapest return have every day of their window searched.

    The pairing is only as good as the data: a return day that failed or was skipped could hide the
    real cheapest counterpart. So for the cheapest one-way flight in each direction, search every
    airport on every day lo..hi days after (outbound) or before (return) that has no search yet.
    Repeats while new searches turn up a new cheapest flight.
    """
    lo, hi = parse_nights(args.nights)
    home = set(expand(args.origin))
    origins, dests = expand(args.origin), expand(args.destination)
    out_routes = [(o, d) for o in origins for d in dests]
    back_routes = [(d, o) for o, d in out_routes]
    added: list[Offer] = []
    for _ in range(rounds):
        ow = [o for o in offers + added if not o.return_date and o.currency == args.currency.upper()]
        outs = [o for o in ow if o.origin in home]
        backs = [o for o in ow if o.origin not in home]
        todo: dict[tuple, SearchRequest] = {}
        for pool, routes, sign in ((outs, back_routes, +1), (backs, out_routes, -1)):
            if not pool:
                continue
            low = min(o.price for o in pool)
            for anchor in [o for o in pool if o.price == low][:max_anchors]:
                for a, b, day in missing_window_days(anchor, searched, routes, lo, hi, sign):
                    todo[(a, b, day.isoformat())] = make_req(args, a, b, day, None)
        if not todo:
            break
        log(f"Filling the 30-day windows of the cheapest flights: {len(todo)} more searches...")
        searched |= set(todo)
        added += run(list(todo.values()), sources, errors, workers=args.workers, log=log)
    return added


def sweep(args, sources, errors: dict, log=print) -> tuple[list[Offer], list[tuple]]:
    """Price every departure date in the window. Returns (calendar offers, date pairs to recheck)."""
    lo, hi = parse_nights(args.nights)
    start, end = window(args, lo, hi, False)
    one_way = args.one_way
    pairs = [(o, d) for o in expand(args.origin) for d in expand(args.destination)]
    cal_sources = [s for s in sources if s.calendar_days]
    log(f"Searching every departure from {start} to {end}"
        f"{'' if one_way else f', trips of {lo if lo == hi else f"{lo}-{hi}"} nights'}.")

    jobs = []
    for s in cal_sources:
        chunks = s.calendar_chunks(start, end)
        stays = [None] if one_way else (sample_stays(lo, hi) if s.calendar_uses_stay else [hi])
        if len(pairs) * len(chunks) * len(stays) > args.max_calls and len(stays) > 1:
            stays = [stays[len(stays) // 2]]
            log(f"  - {s.name}: pricing only {stays[0]}-night trips to stay under --max-calls {args.max_calls}")
        mine = [(s, f"{o}-{d} {a}..{b} stay {st}",
                 (lambda s=s, o=o, d=d, a=a, b=b, st=st: s.calendar(o, d, a, b, st, make_req(args, o, d, a, None))))
                for o, d in pairs for a, b in chunks for st in stays]
        if len(mine) > args.max_calls:
            log(f"  ! {s.name}: {len(mine)} calls needed, capped at --max-calls {args.max_calls}; "
                f"later dates are skipped. Narrow --earliest/--latest or raise --max-calls.")
            mine = mine[:args.max_calls]
        log(f"  {s.name}: {len(mine)} calendar calls")
        jobs += mine

    if jobs:
        found = run_jobs(jobs, args.workers, errors, log)
    else:
        found = []
    # Keep only trips within the wanted length (Aviasales returns any return date).
    found = [o for o in found if one_way or (o.nights is not None and lo <= o.nights <= hi)]

    if not found:
        # No calendar source: search departures directly, every --step days (default: every day),
        # with the middle trip length.
        step = max(1, args.step)
        stay = None if one_way else (lo + hi) // 2
        log(f"No calendar source returned prices; searching {'every departure day' if step == 1 else f'one departure every {step} days'} "
            f"with {stay or 'one-way'} nights instead.")
        pairs_out, d = [], start
        while d <= end:
            for o, dst in pairs:
                pairs_out.append((o, dst, d.isoformat(), (d + timedelta(days=stay)).isoformat() if stay else None))
            d += timedelta(days=step)
        return [], pairs_out

    best: dict[tuple, float] = {}
    for o in found:
        k = (o.origin, o.destination, o.depart_date, o.return_date)
        best[k] = min(best.get(k, o.price), o.price)
    top = sorted(best, key=best.get)[:args.recheck]
    return found, top


def window(args, lo: int, hi: int, split: bool) -> tuple[date, date]:
    start = date.fromisoformat(args.earliest) if args.earliest else date.today() + timedelta(days=7)
    # Calendars price up to ~329 days ahead; in split mode returns go up to `hi` days later.
    end = date.fromisoformat(args.latest) if args.latest else date.today() + timedelta(days=329 - (hi if split else 0))
    return start, end


def split_sweep(args, sources, errors: dict, log=print) -> tuple[list[Offer], list[SearchRequest]]:
    """One-way both ways. Returns (calendar prices, one-way searches to run live)."""
    lo, hi = parse_nights(args.nights)
    start, end = window(args, lo, hi, True)
    bstart, bend = start + timedelta(days=lo), end + timedelta(days=hi)
    origins, dests = expand(args.origin), expand(args.destination)
    legs = [(o, d, start, end) for o in origins for d in dests] + [(d, o, bstart, bend) for o in origins for d in dests]
    log(f"Searching one-way flights: out {start} to {end}, back {bstart} to {bend}; "
        f"pairing each outbound with the cheapest return {lo}-{hi} days later.")

    jobs = []
    for s in [s for s in sources if s.calendar_days]:
        mine = [(s, f"{a}-{b} {x}..{y}", (lambda s=s, a=a, b=b, x=x, y=y: s.calendar(a, b, x, y, None, make_req(args, a, b, x, None))))
                for a, b, st, en in legs for x, y in s.calendar_chunks(st, en)]
        if len(mine) > args.max_calls:
            log(f"  ! {s.name}: {len(mine)} calls needed, capped at --max-calls {args.max_calls}.")
            mine = mine[:args.max_calls]
        log(f"  {s.name}: {len(mine)} calendar calls")
        jobs += mine
    found = run_jobs(jobs, args.workers, errors, log) if jobs else []
    outs = [o for o in found if o.origin in origins]
    backs = [o for o in found if o.origin not in origins]

    if outs and backs:
        reqs: dict[tuple, SearchRequest] = {}
        for o, b, _ in pair_trips(outs, backs, lo, hi)[:args.recheck]:
            for f in (o, b):
                k = (f.origin, f.destination, f.depart_date)
                reqs[k] = make_req(args, f.origin, f.destination, date.fromisoformat(f.depart_date), None)
        return found, list(reqs.values())

    step = max(1, args.step)
    log(f"No calendar source returned prices; searching every {'day' if step == 1 else f'{step} days'} in both directions instead.")
    reqs = []
    for a, b, st, en in legs:
        d = st
        while d <= en:
            reqs.append(make_req(args, a, b, d, None))
            d += timedelta(days=step)
    return [], reqs


def dedupe(offers: list[Offer]) -> list[Offer]:
    """Keep the cheapest copy of the same itinerary within one source."""
    best: dict[tuple, Offer] = {}
    for o in offers:
        k = (o.source, o.kind, o.origin, o.destination, o.depart_date, o.return_date,
             o.airline_label, o.depart_time, o.stops)
        if k not in best or o.price < best[k].price:
            best[k] = o
    return sorted(best.values(), key=lambda o: o.price)


def confirm(cheapest: Offer, offers: list[Offer], tolerance: float = 0.05) -> list[Offer]:
    """Other websites that found a fare for the same route+dates within `tolerance` of the cheapest."""
    hits = {}
    site = SITE.get(cheapest.source, cheapest.source)
    for o in offers:
        s = SITE.get(o.source, o.source)
        if (s != site and o.currency == cheapest.currency
                and o.depart_date == cheapest.depart_date and o.return_date == cheapest.return_date
                and o.destination == cheapest.destination
                and o.price <= cheapest.price * (1 + tolerance)):
            hits.setdefault(s, o)
    return list(hits.values())


def price_calendar(offers: list[Offer]) -> list[dict]:
    """Cheapest price per departure date (any return date), from every offer found."""
    best: dict[str, Offer] = {}
    for o in offers:
        if o.depart_date not in best or o.price < best[o.depart_date].price:
            best[o.depart_date] = o
    return [{"depart_date": d, "return_date": o.return_date, "nights": o.nights, "price": o.price,
             "origin": o.origin, "destination": o.destination, "source": o.source}
            for d, o in sorted(best.items())]


def mode_of(args) -> str:
    if getattr(args, "depart", None):
        return "dates"
    return "anytime" if getattr(args, "round_trip", False) or getattr(args, "one_way", False) else "split"


def build_report(args, names: list[str], offers: list[Offer], errors: dict[str, list[str]],
                 calendar: list[Offer] | None = None) -> dict:
    """Everything the website needs: the search, per-source status, a price calendar and all flights."""
    flights = [o for o in offers if o.kind == "flight"]
    best = flights[0] if flights else None
    mode = mode_of(args)
    best_trip = None
    best_round_trip = None
    combos = None
    cal = price_calendar(list(calendar or []) + flights)
    if mode == "split":
        lo, hi = parse_nights(args.nights)
        outs = [o for o in flights if o.direction == "out"]
        backs = [o for o in flights if o.direction == "back"]
        trips = pair_trips(outs, backs, lo, hi)
        combos = combos_to_dict(cheapest_combos(outs, backs, lo, hi))
        if trips:
            o, b, total = trips[0]
            best_trip = {"out": o.to_dict(), "back": b.to_dict(), "total": total}
        c_outs = [o for o in (calendar or []) if o.direction == "out"] + outs
        c_backs = [o for o in (calendar or []) if o.direction == "back"] + backs
        cal = trip_calendar(pair_trips(c_outs, c_backs, lo, hi))
        rts = [o for o in flights if o.direction == "rt"]
        if rts:
            best_rt = min(rts, key=lambda o: o.price)
            best_round_trip = best_rt.to_dict()
        # Calendar: per departure day, the cheaper of the best pair and the best round trip.
        merged = {c["depart_date"]: c for c in cal}
        for c in price_calendar([o for o in (calendar or []) if o.direction == "rt"] + rts):
            if c["depart_date"] not in merged or c["price"] < merged[c["depart_date"]]["price"]:
                merged[c["depart_date"]] = {**c, "type": "round_trip"}
        cal = [merged[d] for d in sorted(merged)]
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "sample": False,
        "search": {
            "origin": args.origin.upper(), "destination": args.destination.upper(),
            "mode": mode,
            "depart": getattr(args, "depart", None), "return": getattr(args, "return_date", None),
            "flex": getattr(args, "flex", 0),
            "earliest": getattr(args, "earliest", None), "latest": getattr(args, "latest", None),
            "nights": getattr(args, "nights", None), "one_way": getattr(args, "one_way", False),
            "adults": args.adults, "cabin": args.cabin, "currency": args.currency.upper(),
            "max_stops": args.max_stops,
        },
        "sources": {
            n: {"site": SITE.get(n, n), "offers": sum(o.source == n for o in flights),
                "calendar_prices": sum(o.source == n for o in (calendar or [])),
                "errors": errors.get(n, [])[:5], "error_count": len(errors.get(n, []))}
            for n in names
        },
        "best": best.to_dict() if best else None,
        "best_trip": best_trip,
        "best_round_trip": best_round_trip,
        "combos": combos,
        "confirmed_by": [c.to_dict() for c in confirm(best, flights)] if best else [],
        "calendar": cal,
        "offers": [o.to_dict() for o in flights],
    }


def print_combos(combos: dict, cur: str, lo: int, hi: int):
    labels = {"out_first": f"Cheapest outbound + cheapest return {lo}-{hi} days later",
              "back_first": f"Cheapest return + cheapest outbound {lo}-{hi} days before"}
    for k, title in labels.items():
        c = combos.get(k)
        if not c:
            continue
        star = "  <-- cheaper" if combos.get("best") == k else ""
        print(f"\n{title}:{star}")
        for tag, f in (("Out ", c["out"]), ("Back", c["back"])):
            if f:
                print(f"  {tag} {f.depart_date} {f.origin}-{f.destination} {f.price:>7,.0f} {cur}  {f.airline_label[:30]}  {f.link or ''}")
            else:
                print(f"  {tag} none found in the window")
        if c["total"] is not None:
            print(f"  Total {c['total']:,.0f} {cur}, stay {c['stay_days']} days")


def write_json(path, report: dict):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2), encoding="utf-8")


def fmt_dur(m):
    return f"{m // 60}h{m % 60:02d}" if m else "-"


def fmt_bags(o: Offer) -> str:
    if o.bags_checked is None:
        return "?"
    return f"{o.bags_checked} chk" if o.bags_checked else "no chk"


def print_table(offers: list[Offer], top: int):
    hdr = (f"{'#':>3} {'price':>9} {'cur':3} {'site':14} {'route':9} {'depart':10} {'return':10} "
           f"{'stops':>5} {'dur':>6} {'bags':>6}  airlines")
    print(hdr)
    print("-" * len(hdr))
    for i, o in enumerate(offers[:top], 1):
        print(f"{i:>3} {o.price:>9,.0f} {o.currency:3} {SITE.get(o.source, o.source):14} "
              f"{o.origin + '-' + o.destination:9} {o.depart_date:10} {o.return_date or '-':10} "
              f"{o.stops if o.stops is not None else '?':>5} {fmt_dur(o.duration_min):>6} {fmt_bags(o):>6}  "
              f"{o.airline_label[:40]}{'  (cached)' if o.note == 'cached' else ''}")


def print_best(offers: list[Offer]):
    best = offers[0]
    conf = confirm(best, offers)
    print(f"\nBest: {best.price:,.0f} {best.currency} on {SITE.get(best.source, best.source)}, "
          f"{best.origin}-{best.destination} {best.depart_date}"
          f"{' / ' + best.return_date if best.return_date else ''}, {best.airline_label}")
    if conf:
        print("  Also seen on: " + ", ".join(f"{SITE.get(c.source, c.source)} ({c.price:,.0f})" for c in conf))
    else:
        print("  Not seen on another site within 5% for the same dates.")
    if best.note == "cached":
        print("  Note: this is a cached Aviasales price; check the link for the live fare.")
    if best.link:
        print(f"  Book: {best.link}")


def main(argv=None):
    p = argparse.ArgumentParser(prog="flightscan", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--from", dest="origin", default="EZE", help="origin IATA code(s) or alias, comma separated (default EZE)")
    p.add_argument("--to", dest="destination", default="JAPAN", help="destination code(s) or alias, e.g. JAPAN, TYO, NRT,KIX")
    g = p.add_argument_group("any date (default when --depart is not given)")
    g.add_argument("--round-trip", action="store_true",
                   help="search only round-trip tickets (default: one-way pairs and round trips)")
    g.add_argument("--no-round-trips", action="store_true",
                   help="search only one-way pairs, skip round-trip tickets")
    g.add_argument("--earliest", help="first departure date to consider, YYYY-MM-DD (default: a week from today)")
    g.add_argument("--latest", help="last departure date to consider, YYYY-MM-DD (default: about 11 months ahead)")
    g.add_argument("--nights", default=None,
                   help="trip length in nights, e.g. 1-30 (default for one-way pairs) or 14-21 (default with --round-trip)")
    g.add_argument("--one-way", action="store_true", help="only outbound one-way flights, no return")
    g.add_argument("--recheck", type=int, default=8, help="how many of the cheapest trips to recheck live (default 8)")
    g.add_argument("--max-calls", type=int, default=60, help="max calendar calls per source (default 60)")
    g.add_argument("--step", type=int, default=1,
                   help="without calendar sources (no API keys): search one departure every N days (default 1 = every day)")
    g2 = p.add_argument_group("fixed dates")
    g2.add_argument("--depart", help="departure date YYYY-MM-DD")
    g2.add_argument("--return", dest="return_date", help="return date YYYY-MM-DD (omit for one-way)")
    g2.add_argument("--flex", type=int, default=0, help="also search +/- N days around the departure (keeps trip length)")
    p.add_argument("--adults", type=int, default=1)
    p.add_argument("--cabin", default="economy", choices=["economy", "premium-economy", "business", "first"])
    p.add_argument("--max-stops", type=int, default=None)
    p.add_argument("--currency", default="USD")
    p.add_argument("--sources", default=",".join(ALL_SOURCES), help=f"comma list from: {', '.join(ALL_SOURCES)}")
    p.add_argument("--book-links", type=int, default=3, help="get direct airline booking links for this many cheapest Ignav fares (default 3)")
    p.add_argument("--workers", type=int, default=6)
    p.add_argument("--top", type=int, default=20)
    p.add_argument("--csv", help="write all flights to this CSV file")
    p.add_argument("--fresh", action="store_true",
                   help="with --site: publish only this scan's flights instead of keeping earlier scans' results")
    p.add_argument("--json", help="write the search, price calendar and all flights to this JSON file")
    p.add_argument("--site", action="store_true",
                   help="also save results to docs/data/latest.json for the website (commit and push to publish)")
    args = p.parse_args(argv)

    if args.nights is None:
        args.nights = "14-21" if (args.round_trip or args.depart) else "1-30"
    names = [s.strip() for s in args.sources.split(",") if s.strip()]
    bad = [n for n in names if n not in ALL_SOURCES]
    if bad:
        p.error(f"unknown source(s): {', '.join(bad)}")
    try:
        parse_nights(args.nights)
    except ValueError as e:
        p.error(str(e))

    sources = load_sources(names)
    if not sources:
        print("No sources available. See README for API keys.")
        return 1
    errors: dict[str, list[str]] = {}
    calendar: list[Offer] = []

    mode = mode_of(args)
    if args.depart:
        reqs = build_requests(args)
        if not reqs:
            p.error("no dates to search (all in the past?)")
    elif mode == "split":
        calendar, reqs = split_sweep(args, sources, errors)
        if not args.no_round_trips:
            # Round-trip tickets are often cheaper than two one-ways, so search them too.
            rt_cal, top = sweep(args, sources, errors)
            calendar += rt_cal
            reqs += [make_req(args, o, d, date.fromisoformat(dep), date.fromisoformat(ret))
                     for o, d, dep, ret in top if ret]
        print(f"\nSearching {len(reqs)} flights live...")
    else:
        calendar, top = sweep(args, sources, errors)
        reqs = [make_req(args, o, d, date.fromisoformat(dep), date.fromisoformat(ret) if ret else None)
                for o, d, dep, ret in top]
        if calendar and top:
            print("\nCheapest dates found:")
            for o, d, dep, ret in top:
                price = min(c.price for c in calendar
                            if (c.origin, c.destination, c.depart_date, c.return_date) == (o, d, dep, ret))
                print(f"  {dep}{' / ' + ret if ret else ''}  {o}-{d}  from {price:,.0f} {args.currency.upper()}")
        print("\nChecking those dates live for flight details, bags and booking links...")
    offers = run(reqs, sources, errors, workers=args.workers)
    if mode == "split":
        searched = {(r.origin, r.destination, r.depart.isoformat()) for r in reqs if not r.return_date}
        free = [s for s in sources if not s.env_key]  # keyed sources have small monthly quotas
        if free:
            offers += complete_windows(args, offers, searched, free, errors)
    if mode == "split" and not args.no_round_trips:
        # Also price the best one-way pairs' exact dates as a single round-trip ticket.
        lo, hi = parse_nights(args.nights)
        home = set(expand(args.origin))
        ow = [o for o in offers if not o.return_date]
        pairs = pair_trips([o for o in ow if o.origin in home], [o for o in ow if o.origin not in home], lo, hi)
        seen = {(r.origin, r.destination, r.depart, r.return_date) for r in reqs}
        extra = []
        for o, b, _ in pairs[:10]:
            r = make_req(args, o.origin, o.destination, date.fromisoformat(o.depart_date), date.fromisoformat(b.depart_date))
            if (r.origin, r.destination, r.depart, r.return_date) not in seen:
                seen.add((r.origin, r.destination, r.depart, r.return_date))
                extra.append(r)
        if extra:
            print(f"Checking the best pairs' dates as round-trip tickets ({len(extra)} searches)...")
            offers += run(extra, sources, errors, workers=args.workers)
    offers = dedupe(offers)
    offers = [o for o in offers if o.kind == "flight"]
    if mode == "split":
        home = set(expand(args.origin))
        for o in offers + calendar:
            o.direction = "rt" if o.return_date else ("out" if o.origin in home else "back")
    for s in sources:
        s.add_booking_links(offers, args.book_links)

    counts = {n: sum(o.source == n for o in offers) for n in names}
    print("\nResults per source: " + ", ".join(f"{n} {c}" for n, c in counts.items()))
    if any(c == 0 for n, c in counts.items() if n not in errors):
        print("  (0 can mean no flights, a skipped source, or for google_flights that Google served a page without results)")
    cur = args.currency.upper()
    other_cur = [o for o in offers if o.currency != cur]
    offers = [o for o in offers if o.currency == cur]
    calendar = [o for o in calendar if o.currency == cur]
    print()
    if errors:
        for src, errs in errors.items():
            print(f"  ! {src}: {len(errs)} failed, e.g. {errs[0]}")
    if other_cur:
        print(f"  ! dropped {len(other_cur)} offers priced in another currency")
    if args.site:
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        site_offers = offers
        if not args.fresh:
            old = load_previous(SITE_JSON)
            site_offers = merge_offers(offers, old, set(expand(args.origin)), now)
            kept = len(site_offers) - len(offers)
            if kept:
                print(f"Kept {kept} flights from earlier scans that this scan did not search again (--fresh to drop them)")
        if site_offers:
            write_json(SITE_JSON, build_report(args, names, site_offers, errors, calendar))
            print(f"Saved {len(site_offers)} flights for the website to {SITE_JSON}")
        else:
            print("No flights found, so the website file was left as it was.")
    if not offers:
        print("No flights found.")
        return 1

    if mode == "split":
        lo, hi = parse_nights(args.nights)
        trips = pair_trips([o for o in offers if o.direction == "out"], [o for o in offers if o.direction == "back"], lo, hi)
        combos = cheapest_combos([o for o in offers if o.direction == "out"], [o for o in offers if o.direction == "back"], lo, hi)
        print_combos(combos, cur, lo, hi)
        print(f"\nCheapest trips (two one-way flights, return {lo}-{hi} days later), {args.adults} adult(s):\n")
        for i, (o, b, total) in enumerate(trips[:args.top], 1):
            print(f"{i:>3} {total:>9,.0f} {cur}  out {o.depart_date} {o.origin}-{o.destination} {o.price:,.0f} "
                  f"{o.airline_label[:25]:25}  back {b.depart_date} {b.origin}-{b.destination} {b.price:,.0f} {b.airline_label[:25]}")
        rts = [o for o in offers if o.direction == "rt"]
        if rts:
            print("\nCheapest round-trip tickets:\n")
            print_table(rts, min(args.top, 5))
            if not trips or rts[0].price < trips[0][2]:
                print(f"\nCheapest overall: round trip {rts[0].price:,.0f} {cur}, {rts[0].depart_date} / {rts[0].return_date}, "
                      f"{rts[0].airline_label}  {rts[0].link or ''}")
        if trips:
            o, b, total = trips[0]
            print(f"\nBest one-way pair: {total:,.0f} {cur} (bags not included)")
            print(f"  Out:  {o.depart_date} {o.origin}-{o.destination} {o.price:,.0f} {o.airline_label}  {o.link or ''}")
            print(f"  Back: {b.depart_date} {b.origin}-{b.destination} {b.price:,.0f} {b.airline_label}  {b.link or ''}")
        else:
            print("No outbound and return pair found within the trip length.")

    trip = "one way" if (args.one_way if not args.depart else not args.return_date) else "round trip"
    if mode != "split":
        print(f"\nCheapest {trip} flights, {args.adults} adult(s), {args.cabin}:\n")
        print_table(offers, args.top)
        print_best(offers)

    if args.csv:
        with open(args.csv, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(offers[0].to_dict()))
            w.writeheader()
            w.writerows(o.to_dict() for o in offers)
        print(f"\nSaved {len(offers)} flights to {args.csv}")
    if args.json:
        write_json(args.json, build_report(args, names, offers, errors, calendar))
        print(f"Saved {len(offers)} flights to {args.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
