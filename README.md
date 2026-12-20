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

```powershell
# Buenos Aires (EZE) to Japan (Narita, Haneda, Kansai), round trip, +/- 3 days
python -m flightscan --from EZE --to JAPAN --depart 2027-03-10 --return 2027-03-31 --flex 3

# One-way to Tokyo only, nonstop or 1 stop, save everything to CSV
python -m flightscan --to TYO --depart 2027-03-10 --max-stops 1 --csv results.csv

# Only the free, no-key sources
python -m flightscan --to NRT --depart 2027-03-10 --sources google_flights,aviasales
```

Aliases: `JAPAN` = NRT, HND, KIX. `TYO`/`TOKYO` = NRT, HND. `OSA` = KIX, ITM. `BUE` = EZE, AEP.
You can also pass any IATA codes separated by commas.

Watch the search count: every source runs once per airport pair per date. `--to JAPAN --flex 3`
is 3 airports x 7 dates = 21 searches per source, which uses 21 of SerpApi's 250 monthly searches.

## Website (GitHub Pages)

The `docs/` folder is a small static page that shows a scan: the cheapest fare with a
"Confirmed by" badge when a second source has the same airports and dates within 5%, a chart of
the cheapest fare per departure date, the cheapest fare per source, and a sortable, filterable
table of every offer with its source. It runs entirely in the browser and needs no API keys.

Live page: https://nachotassino.github.io/flight-tracker/

To publish a scan, add `--site`, then commit and push the results file:

```powershell
python -m flightscan --to JAPAN --depart 2027-03-10 --return 2027-03-31 --flex 3 --site
git add docs/data/latest.json
git commit -m "New scan"
git push
```

The page shows `docs/data/latest.json` and falls back to `docs/data/sample.json` (made-up prices,
clearly marked) until the first real scan is pushed. You can also open any JSON written with
`--json` from your computer with the file picker; it stays in your browser.
Note: the repository is public, so a published scan is visible to anyone with the link.

To preview locally: `python -m http.server -d docs 8000`, then open http://localhost:8000.

## Assumptions in v0.1
- Default origin is EZE (Buenos Aires Ezeiza) and default destination is JAPAN.
- Prices are in USD for all sources so they compare directly; offers in another currency are dropped.
- Google Flights round-trip prices are the round-trip total shown on the outbound list.
- "Confirmed" means another source found a fare for the same airport pair and dates within 5% of the cheapest.
- Prices shown are for all passengers combined, as each source reports them.

## Tests
```
pip install pytest
python -m pytest tests
```
