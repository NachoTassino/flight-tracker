"""Scan several flight-price sources and find the cheapest flights.

Any date (default): sweeps every departure date in the next ~11 months with price calendars,
then rechecks the cheapest dates live on every source for flight details, bags and booking links.
    python -m flightscan --from EZE --to JAPAN --nights 14-21

Fixed dates:
    python -m flightscan --from EZE --to JAPAN --depart 2027-03-10 --return 2027-03-31 --flex 3
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from .models import Offer, SearchRequest, SourceUnavailable
from .sources import ALL_SOURCES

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


def run_jobs(jobs, workers: int, errors: dict, log=print) -> list[Offer]:
    """jobs: list of (source, label, callable). One failing call never stops the scan."""
    offers: list[Offer] = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(fn): (s, label) for s, label, fn in jobs}
        for f in as_completed(futs):
            s, label = futs[f]
            try:
                offers += f.result()
            except Exception as e:
                errors.setdefault(s.name, []).append(f"{label}: {str(e)[:160]}")
    return offers


def run(reqs: list[SearchRequest], sources, errors: dict, workers: int = 6, log=print) -> list[Offer]:
    jobs = [(s, f"{r.origin}-{r.destination} {r.depart}", (lambda s=s, r=r: s.search(r)))
            for s in sources for r in reqs]
    log(f"Running {len(jobs)} searches: {len(sources)} sources x {len(reqs)} route/date combos...")
    return run_jobs(jobs, workers, errors, log)


def sweep(args, sources, errors: dict, log=print) -> tuple[list[Offer], list[tuple]]:
    """Price every departure date in the window. Returns (calendar offers, date pairs to recheck)."""
    start = date.fromisoformat(args.earliest) if args.earliest else date.today() + timedelta(days=7)
    end = date.fromisoformat(args.latest) if args.latest else date.today() + timedelta(days=329)
    lo, hi = parse_nights(args.nights)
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


def build_report(args, names: list[str], offers: list[Offer], errors: dict[str, list[str]],
                 calendar: list[Offer] | None = None) -> dict:
    """Everything the website needs: the search, per-source status, a price calendar and all flights."""
    flights = [o for o in offers if o.kind == "flight"]
    best = flights[0] if flights else None
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "sample": False,
        "search": {
            "origin": args.origin.upper(), "destination": args.destination.upper(),
            "mode": "dates" if getattr(args, "depart", None) else "anytime",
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
        "confirmed_by": [c.to_dict() for c in confirm(best, flights)] if best else [],
        "calendar": price_calendar(list(calendar or []) + flights),
        "offers": [o.to_dict() for o in flights],
    }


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


def main(argv=None):
    p = argparse.ArgumentParser(prog="flightscan", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--from", dest="origin", default="EZE", help="origin IATA code(s) or alias, comma separated (default EZE)")
    p.add_argument("--to", dest="destination", default="JAPAN", help="destination code(s) or alias, e.g. JAPAN, TYO, NRT,KIX")
    g = p.add_argument_group("any date (default when --depart is not given)")
    g.add_argument("--earliest", help="first departure date to consider, YYYY-MM-DD (default: a week from today)")
    g.add_argument("--latest", help="last departure date to consider, YYYY-MM-DD (default: about 11 months ahead)")
    g.add_argument("--nights", default="14-21", help="trip length range in nights, e.g. 14-21 (default) or 21")
    g.add_argument("--one-way", action="store_true", help="one-way trips instead of round trips")
    g.add_argument("--recheck", type=int, default=5, help="how many of the cheapest date pairs to recheck live (default 5)")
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
    p.add_argument("--json", help="write the search, price calendar and all flights to this JSON file")
    p.add_argument("--site", action="store_true",
                   help="also save results to docs/data/latest.json for the website (commit and push to publish)")
    args = p.parse_args(argv)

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

    if args.depart:
        reqs = build_requests(args)
        if not reqs:
            p.error("no dates to search (all in the past?)")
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
    offers = dedupe(offers)
    offers = [o for o in offers if o.kind == "flight"]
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
        write_json(SITE_JSON, build_report(args, names, offers, errors, calendar))
        print(f"Saved {len(offers)} flights for the website to {SITE_JSON}")
    if not offers:
        print("No flights found.")
        return 1

    trip = "one way" if (args.one_way if not args.depart else not args.return_date) else "round trip"
    print(f"\nCheapest {trip} flights, {args.adults} adult(s), {args.cabin}:\n")
    print_table(offers, args.top)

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
