# flightscan (v0.1)

Searches several flight-price sources at once for the same route and dates, normalizes
the results into one table, and shows the cheapest offers, which source each came from,
and whether a second source confirms the cheapest fare.

## Sources

| Source | What it is | Key needed | Cost | Live or cached |
|---|---|---|---|---|
| `google_flights` | Google Flights, scraped with the open-source `faster-flights` library | none | free | live, but unofficial: can break if Google changes its page |
| `aviasales` | Aviasales prices from the Travelpayouts Data API | `TRAVELPAYOUTS_TOKEN` | free | **cached** from other users' searches in the last few days |
| `serpapi_google` | Google Flights through SerpApi | `SERPAPI_KEY` | free plan: 250 searches/month | live |
| `ignav` | Ignav fare API | `IGNAV_API_KEY` | first 1,000 requests free, then $2 per 1,000 | live |

Not included, and why: Amadeus closed its free self-service API in July 2026; Kiwi Tequila
and Skyscanner are invite or partner only; Duffel's free test mode returns fake airlines.

Sources without a key are skipped, so it runs with just `google_flights` out of the box.

## Setup (Windows)

You need Git and Python 3.10 or newer (python.org, tick "Add python.exe to PATH").
Run these in PowerShell:

```powershell
# 1. Get the code (pick any folder you like)
cd C:\claudio
git clone https://github.com/NachoTassino/flight-tracker.git
cd flight-tracker

# 2. Make a virtual environment and install the dependencies
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

If PowerShell says running scripts is disabled, run this once and then activate again:
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`

### Optional API keys

The tool works without keys (Google Flights only). Each key you add turns on one more
source. `setx` saves the key for good, but only **new** PowerShell windows see it, so close
the window and open a new one afterwards (then `cd` back and activate the venv again).

```powershell
setx TRAVELPAYOUTS_TOKEN "your-travelpayouts-token"
setx SERPAPI_KEY "your-serpapi-key"
setx IGNAV_API_KEY "your-ignav-key"
```

Where to get keys:
- Travelpayouts: sign up at travelpayouts.com, then Profile > API token.
- SerpApi: serpapi.com/users/sign_up, key on the dashboard.
- Ignav: ignav.com, verify your email to get a key.

Never commit your keys to this repository.

### First search

```powershell
python -m flightscan --from EZE --to JAPAN --depart 2027-03-10 --return 2027-03-31
```

### Next time

```powershell
cd C:\claudio\flight-tracker
.venv\Scripts\Activate.ps1
git pull                      # get the latest version
python -m flightscan --to JAPAN --depart 2027-03-10 --return 2027-03-31
```

## Usage

### Default: two one-way flights, any date

With no dates, flightscan searches **one-way flights both ways**: Buenos Aires to Japan for
every departure day in about the next 10 months, and Japan to Buenos Aires for every day up to
30 days after that. It then pairs each outbound flight with the **cheapest return that leaves 1 to
30 days later**, and shows the cheapest pairs with both links and the total. The total doesn't
include bags. The two tickets are separate, and the return may leave from another Japanese airport.

It also searches **round-trip tickets**, because on many routes they cost less than two one-ways.
It searches every departure day with a stay in the middle of `--nights`, and the exact dates of the
10 best one-way pairs. The page puts whichever is cheapest on top. `--no-round-trips` skips them.

**Cheapest one-way flights.** The scan and the page also build two trips from the cheapest single
flights: (1) the cheapest outbound on any date plus the cheapest return up to 30 days later, and
(2) the cheapest return on any date plus the cheapest outbound up to 30 days before it. Each shows
its total and how many days the stay is (anything from 1 to 30), and the cheaper one is highlighted.
To make sure nothing hides in a gap, the scan retries failed searches once and then searches every
airport on every day of those two 30-day windows that has no result yet (Google Flights only, so no
API quota is spent). Routes with far fewer priced days than the others are flagged on the page.

```powershell
python -m flightscan --to JAPAN --site                 # pair returns 1-30 days later (default)
python -m flightscan --to JAPAN --nights 10-30 --site  # stay at least 10 days
python -m flightscan --to JAPAN --earliest 2027-05-01 --latest 2027-10-31
```

With API keys, price calendars cover the dates in a few calls per source (SerpApi 60 days per
call, Ignav 31, Aviasales one month), and only the cheapest `--recheck` pairs (default 8) are then
searched live. Without keys it searches Google Flights for every day in both directions, about
1,900 searches; `--step 2` halves that. `--max-calls` (default 60) caps calendar calls per source.

### Round trips only

```powershell
python -m flightscan --to JAPAN --round-trip --nights 14-21
```

### Fixed dates

```powershell
# Buenos Aires (EZE) to Japan (Narita, Haneda, Kansai), round trip, +/- 3 days
python -m flightscan --from EZE --to JAPAN --depart 2027-03-10 --return 2027-03-31 --flex 3

# One-way to Tokyo only, nonstop or 1 stop, save everything to CSV
python -m flightscan --to TYO --depart 2027-03-10 --max-stops 1 --csv results.csv
```

Aliases: `JAPAN` = NRT, HND, KIX. `TYO`/`TOKYO` = NRT, HND. `OSA` = KIX, ITM. `BUE` = EZE, AEP.
You can also pass any IATA codes separated by commas.

### Bags and booking links

Each flight shows the bags included when a source says so: Ignav gives checked and carry-on
allowances, and Google Flights (SerpApi) notes like "Checked baggage for a fee". For the cheapest
Ignav fares (`--book-links`, default 3) flightscan asks Ignav for a direct airline booking link.
Other fares link to the Aviasales or Google Flights page for those dates.

## Website (GitHub Pages)

The `docs/` folder is a page made for planning a trip: the cheapest flight with its dates, times,
bags and a booking button; a calendar of the cheapest days to fly; and a list of flights you can
filter by stops and "checked bag included". The same flight found on several sites shows once,
with "2 sites agree". It runs entirely in the browser and needs no API keys.

Live page: https://nachotassino.github.io/flight-tracker/docs/

To publish a scan, add `--site`, then commit and push the results file. Publishing **keeps earlier
real results**: flights from the previous file stay unless this scan searched the same route and
dates again (then the new price wins). Past departures and prices older than 7 days are dropped,
and the page shows "price seen ..." for fares from an earlier scan. `--fresh` publishes only this
scan. A scan that finds nothing leaves the file as it was.

```powershell
python -m flightscan --to JAPAN --site
git add docs/data/latest.json
git commit -m "New scan"
git push
```

The page shows only real scans from `docs/data/latest.json`; until one is pushed it says so.
Note: the repository is public, so a published scan is visible to anyone with the link.

To preview locally: `python -m http.server -d docs 8000`, then open http://localhost:8000.

## Assumptions in v0.1
- Default origin is EZE (Buenos Aires Ezeiza) and default destination is JAPAN.
- Prices are in USD for all sources so they compare directly; offers in another currency are dropped.
- Google Flights round-trip prices are the round-trip total shown on the outbound list.
- "Confirmed" / "sites agree" means another website (Google Flights, Aviasales, Ignav) has the same airports and dates within 5%. The two Google sources count as one site.
- A calendar price can be a little lower than the live recheck: calendars are cached and change.
- Trip lengths on calendars that need one are sampled at the shortest, middle and longest of `--nights`.
- Prices shown are for all passengers combined, as each source reports them.

## Tests
```
pip install pytest
python -m pytest tests
```
