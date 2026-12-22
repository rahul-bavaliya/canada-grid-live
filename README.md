# Grid Live: Canada and the US

A 3D map of the Canadian and US power grid with live outages. Demo project: many sources are public but state no reuse licence. FastAPI backend, MapLibre GL front end, no API keys.

## Run it

    python -m venv .venv
    source .venv/bin/activate        # Windows: .venv\Scripts\activate
    pip install -r requirements.txt
    uvicorn backend.main:app --reload

Open http://localhost:8000. Tests: `python -m pytest tests` and `node --test tests/*.mjs`.
Docker: `docker build -t gridlive . && docker run -p 8000:8000 gridlive`.

## Deploy on Vercel

New Project, import this repo, Deploy. `pyproject.toml` tells Vercel where the app is.

## Deploy on Render

New > Web Service, pick this repo, keep Docker, choose Free. Every push to `main` redeploys.

The server checks each utility about every 30 seconds while someone has the page open. Utilities
publish on their own schedule, often every 5 to 15 minutes.

## Alerts

New outages are listed under New alerts with the time they arrived. Notifications are optional, can be limited to one
map area, and work only while the page is open. Alerts for a closed page would need a push server and a database.
Times show in the visitor's own time zone.

## Where the data comes from

| Layer | Source | Notes |
|---|---|---|
| Lines, towers, substations | OpenStreetMap via OpenInfraMap tiles | Best-effort service; host your own tiles before launch |
| Local lines, Saskatchewan | SaskPower Look Up and Live map | Overhead primary, secondary, service wires, poles |
| Local lines, Alberta | Utility Safety Partners Look Up and Live map | Overhead lines of participating utilities |
| BC Hydro | JSON behind its outage map | Outage polygons |
| SaskPower | JSON behind its outage page | Region name only |
| Manitoba Hydro | Public ArcGIS layer | Outage polygons |
| Hydro-Québec | Official open data | Markers |
| Nova Scotia Power | github.com/danp/nspoweroutages | 10-minute mirror, polygons and markers |
| Local lines, Ontario | Ontario Energy Board capacity map | Bands around feeders, not exact wires |
| Local lines, US | Utility hosting-capacity maps | See `_US` in `backend/official.py`; `/api/sources` tests each one |
| Outages, other provinces | Each utility's outage map | See `backend/feeds_more.py` |
| Outages, US | California OES, Duke Energy, ORNL ODIN | ODIN is totals per county |
| House trace | OpenInfraMap tiles, then OSM street routing | Follows mapped lines; otherwise a street-based estimate |
| Address search | Nominatim | Low volume only |
| Imagery, buildings, terrain | Esri, OpenFreeMap, AWS terrain tiles | Check Esri's terms before commercial use |

Nova Scotia Power's line map is deliberately not used: its terms forbid copying without written consent.

## What the app can and cannot claim

- Utilities publish the affected area, not the failed line. Red lines are mapped lines inside an outage.
- The link from a house to its feeder is not public. The trace is an estimate.
- Dashed yellow-green lines are sketched from back lanes, streets and buildings (`web/estimate.js`), only where no real local line is mapped.
- Not for safety decisions. Treat every downed line as live and call 911.

## Add a utility

In `backend/feeds.py`, write a `parse_x` function returning `outage(...)` features and a `fetch_x`, then add it to `FEEDS`.

## Before going public

1. Check that `USER_AGENT` in `backend/main.py` still points to a page where people can reach you.
2. Ask SaskPower and Utility Safety Partners about reusing their line data; their maps state no reuse licence.
   Ask each utility about its outage feed; only Hydro-Québec's feed is published as open data.
3. Host your own line tiles from an OpenStreetMap extract of Canada.
