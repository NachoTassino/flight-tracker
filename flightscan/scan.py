"""Scan several flight-price sources and show the cheapest offers.

Example:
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


def expand(code: str) -> list[str]:
    out: list[str] = []
    for part in code.upper().replace(" ", "").split(","):
        out += ALIASES.get(part, [part])
    return list(dict.fromkeys(out))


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
                reqs.append(SearchRequest(
                    origin=o, destination=dst, depart=d,
                    return_date=(d + stay) if stay is not None else None,
                    adults=args.adults, cabin=args.cabin,
                    currency=args.currency.upper(), max_stops=args.max_stops,
                ))
    return reqs


def run(reqs: list[SearchRequest], source_names: list[str], workers: int = 6, log=print):
    sources = []
    for name in source_names:
        src = ALL_SOURCES[name]()
        try:
            src.check()
            sources.append(src)
        except SourceUnavailable as e:
            log(f"  - skipping {name}: {e}")
    if not sources:
        log("No sources available. See README for API keys.")
        return [], {}

    offers: list[Offer] = []
    errors: dict[str, list[str]] = {}
    jobs = [(s, r) for s in sources for r in reqs]
    log(f"Running {len(jobs)} searches: {len(sources)} sources x {len(reqs)} route/date combos...")
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(s.search, r): (s, r) for s, r in jobs}
        for f in as_completed(futs):
            s, r = futs[f]
            try:
                offers += f.result()
            except Exception as e:  # one failing source never stops the scan
                errors.setdefault(s.name, []).append(f"{r.origin}-{r.destination} {r.depart}: {str(e)[:160]}")
    return offers, errors


def dedupe(offers: list[Offer]) -> list[Offer]:
    """Keep the cheapest copy of the same itinerary within one source."""
    best: dict[tuple, Offer] = {}
    for o in offers:
        k = (o.source, o.origin, o.destination, o.depart_date, o.return_date,
             o.airline_label, o.depart_time, o.stops)
        if k not in best or o.price < best[k].price:
            best[k] = o
    return sorted(best.values(), key=lambda o: o.price)


def confirm(cheapest: Offer, offers: list[Offer], tolerance: float = 0.05) -> list[Offer]:
    """Other sources that found a fare for the same route+dates within `tolerance` of the cheapest."""
    hits = {}
    for o in offers:
        if (o.source != cheapest.source and o.currency == cheapest.currency
                and o.depart_date == cheapest.depart_date and o.return_date == cheapest.return_date
                and o.destination == cheapest.destination
                and o.price <= cheapest.price * (1 + tolerance)):
            hits.setdefault(o.source, o)
    return list(hits.values())


SITE_JSON = Path(__file__).resolve().parent.parent / "docs" / "data" / "latest.json"


def build_report(args, names: list[str], offers: list[Offer], errors: dict[str, list[str]]) -> dict:
    """Everything the website needs: the search, per-source status and all offers (cheapest first)."""
    best = offers[0] if offers else None
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "sample": False,
        "search": {
            "origin": args.origin.upper(), "destination": args.destination.upper(),
            "depart": args.depart, "return": args.return_date, "flex": args.flex,
            "adults": args.adults, "cabin": args.cabin, "currency": args.currency.upper(),
            "max_stops": args.max_stops,
        },
        "sources": {
            n: {"offers": sum(o.source == n for o in offers), "errors": errors.get(n, [])[:5],
                "error_count": len(errors.get(n, []))}
            for n in names
        },
        "best": best.to_dict() if best else None,
        "confirmed_by": [c.to_dict() for c in confirm(best, offers)] if best else [],
        "offers": [o.to_dict() for o in offers],
    }


def write_json(path, report: dict):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2), encoding="utf-8")


def fmt_dur(m):
    return f"{m // 60}h{m % 60:02d}" if m else "-"


def print_table(offers: list[Offer], top: int):
    hdr = f"{'#':>3} {'price':>9} {'cur':3} {'source':15} {'route':9} {'depart':10} {'return':10} {'stops':>5} {'dur':>6}  airlines"
    print(hdr)
    print("-" * len(hdr))
    for i, o in enumerate(offers[:top], 1):
        print(f"{i:>3} {o.price:>9,.0f} {o.currency:3} {o.source:15} {o.origin + '-' + o.destination:9} "
              f"{o.depart_date:10} {o.return_date or '-':10} {o.stops if o.stops is not None else '?':>5} "
              f"{fmt_dur(o.duration_min):>6}  {o.airline_label[:40]}{'  (cached)' if o.note == 'cached' else ''}")


def main(argv=None):
    p = argparse.ArgumentParser(prog="flightscan", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--from", dest="origin", default="EZE", help="origin IATA code(s) or alias, comma separated (default EZE)")
    p.add_argument("--to", dest="destination", default="JAPAN", help="destination code(s) or alias, e.g. JAPAN, TYO, NRT,KIX")
    p.add_argument("--depart", required=True, help="departure date YYYY-MM-DD")
    p.add_argument("--return", dest="return_date", help="return date YYYY-MM-DD (omit for one-way)")
    p.add_argument("--flex", type=int, default=0, help="also search +/- N days around the departure (keeps trip length)")
    p.add_argument("--adults", type=int, default=1)
    p.add_argument("--cabin", default="economy", choices=["economy", "premium-economy", "business", "first"])
    p.add_argument("--max-stops", type=int, default=None)
    p.add_argument("--currency", default="USD")
    p.add_argument("--sources", default=",".join(ALL_SOURCES), help=f"comma list from: {', '.join(ALL_SOURCES)}")
    p.add_argument("--top", type=int, default=20)
    p.add_argument("--csv", help="write all offers to this CSV file")
    p.add_argument("--json", help="write the search and all offers to this JSON file")
    p.add_argument("--site", action="store_true",
                   help="also save results to docs/data/latest.json for the website (commit and push to publish)")
    args = p.parse_args(argv)

    names = [s.strip() for s in args.sources.split(",") if s.strip()]
    bad = [n for n in names if n not in ALL_SOURCES]
    if bad:
        p.error(f"unknown source(s): {', '.join(bad)}")

    reqs = build_requests(args)
    if not reqs:
        p.error("no dates to search (all in the past?)")
    offers, errors = run(reqs, names)
    offers = dedupe(offers)

    counts = {n: sum(o.source == n for o in offers) for n in names}
    print("\nResults per source: " + ", ".join(f"{n} {c}" for n, c in counts.items()))
    if any(c == 0 for n, c in counts.items() if n not in errors):
        print("  (0 can mean no flights, a skipped source, or for google_flights that Google served a page without results)")
    other_cur = [o for o in offers if o.currency != args.currency.upper()]
    offers = [o for o in offers if o.currency == args.currency.upper()]
    print()
    if errors:
        for src, errs in errors.items():
            print(f"  ! {src}: {len(errs)} failed, e.g. {errs[0]}")
    if other_cur:
        print(f"  ! dropped {len(other_cur)} offers priced in another currency")
    if args.site:
        write_json(SITE_JSON, build_report(args, names, offers, errors))
        print(f"Saved {len(offers)} offers for the website to {SITE_JSON}")
    if not offers:
        print("No offers found.")
        return 1

    trip = "round trip" if args.return_date else "one way"
    print(f"\nCheapest {trip} offers, {args.adults} adult(s), {args.cabin}:\n")
    print_table(offers, args.top)

    print("\nCheapest per source:")
    seen = set()
    for o in offers:
        if o.source not in seen:
            seen.add(o.source)
            print(f"  {o.source:15} {o.price:>9,.0f} {o.currency}  {o.origin}-{o.destination} {o.depart_date}  {o.airline_label[:40]}")
    for name in names:
        if name not in seen and name not in errors:
            print(f"  {name:15} no results")

    best = offers[0]
    conf = confirm(best, offers)
    print(f"\nBest: {best.price:,.0f} {best.currency} on {best.source}, {best.origin}-{best.destination} "
          f"{best.depart_date}{' / ' + best.return_date if best.return_date else ''}, {best.airline_label}")
    if conf:
        print("  Confirmed by: " + ", ".join(f"{c.source} ({c.price:,.0f})" for c in conf))
    else:
        print("  Not confirmed by another source within 5% for the same dates.")
    if best.note == "cached":
        print("  Note: this is a cached Aviasales price; check the link for the live fare.")
    if best.link:
        print(f"  Link: {best.link}")

    if args.csv:
        with open(args.csv, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(offers[0].to_dict()))
            w.writeheader()
            w.writerows(o.to_dict() for o in offers)
        print(f"\nSaved {len(offers)} offers to {args.csv}")
    if args.json:
        write_json(args.json, build_report(args, names, offers, errors))
        print(f"Saved {len(offers)} offers to {args.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
