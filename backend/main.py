from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Query, Response
from fastapi.staticfiles import StaticFiles

from .feeds import FEEDS, Store
from .feeds_more import MORE_FEEDS
from .official import DETAIL_Z, OVERVIEW_Z, SOURCES, check_sources, fetch_tile, house_connection
from .tiles import fetch_elements
from .trace import trace

# OSM services require a way to identify and reach the app owner.
USER_AGENT = "canada-grid-live/0.1 (+https://github.com/rahul-bavaliya/canada-grid-live)"
STREETS = "https://routing.openstreetmap.de/routed-foot/route/v1/foot/{},{};{},{}"
NOMINATIM = "https://nominatim.openstreetmap.org/search"

store = Store(FEEDS + MORE_FEEDS)
cache: dict = {}


@asynccontextmanager
async def lifespan(app):
    async with httpx.AsyncClient(headers={"User-Agent": USER_AGENT}, timeout=20, follow_redirects=True) as c:
        app.state.http = c
        yield


app = FastAPI(title="Canada Grid Live", lifespan=lifespan)


def remember(key, value):
    if len(cache) > 500:
        cache.pop(next(iter(cache)))
    cache[key] = value
    return value


@app.get("/api/outages")
async def outages(response: Response):
    # Let the host's CDN share one answer between visitors for 10 s.
    response.headers["Cache-Control"] = "public, max-age=0, s-maxage=10"
    return await store.snapshot(app.state.http)


@app.get("/api/status")
async def status():
    """Every feed, with how many of its outages carry a start and a restore time."""
    snap = await store.snapshot(app.state.http)
    has = lambda f, k: sum(1 for x in snap["features"] if x["properties"]["feed"] == f["id"] and x["properties"][k])
    latest = lambda f: max((datetime.fromisoformat(x["properties"]["start"]).astimezone(timezone.utc).isoformat() for x in snap["features"]
                            if x["properties"]["feed"] == f["id"] and x["properties"]["start"]), default=None)
    return [f | {"with_start": has(f, "start"), "with_etr": has(f, "etr"), "latest_start": latest(f)} for f in snap["feeds"]]


@app.get("/api/coverage")
async def coverage(response: Response):
    response.headers["Cache-Control"] = "public, max-age=600, s-maxage=3600"
    return sorted({s.box for s in SOURCES})


@app.get("/api/sources")
async def sources(response: Response):
    response.headers["Cache-Control"] = "public, max-age=0, s-maxage=600"
    return await check_sources(app.state.http)


@app.get("/api/lines/{z}/{x}/{y}")
async def official_lines(response: Response, z: int, x: int, y: int):
    if z not in (OVERVIEW_Z, DETAIL_Z) or not (0 <= x < 2 ** z and 0 <= y < 2 ** z):
        raise HTTPException(404)
    key = ("lines", z, x, y)
    if key not in cache:
        data = await fetch_tile(app.state.http, z, x, y)
        if data["failed"]:
            response.headers["Cache-Control"] = "no-store"
            return data
        remember(key, data)
    # Lines change rarely; a day in the CDN keeps load off the utilities.
    response.headers["Cache-Control"] = "public, max-age=3600, s-maxage=86400"
    return cache[key]


@app.get("/api/trace")
async def trace_house(response: Response, lat: float = Query(ge=18, le=84), lon: float = Query(ge=-180, le=-52)):
    response.headers["Cache-Control"] = "public, max-age=0, s-maxage=86400"
    key = ("trace", round(lat, 5), round(lon, 5))
    if key in cache:
        return cache[key]
    try:
        elements = await fetch_elements(app.state.http, lat, lon)
        subs = [{"name": e["tags"].get("name"), "operator": e["tags"].get("operator"), "voltage": e["tags"].get("voltage"),
                 "coordinates": [e["lon"], e["lat"]]} for e in elements if e["tags"].get("power") == "substation"]
        real = await house_connection(app.state.http, lat, lon, subs)
        if real:
            return remember(key, real)
        result = trace(lat, lon, elements)
    except (httpx.HTTPError, ValueError, IndexError):
        raise HTTPException(502, "The power line map is not responding. Try again in a minute.")
    if result["quality"] != "traced" and result["substation"]:
        await add_street_route(result, lat, lon)
        if not result["route"]:
            response.headers["Cache-Control"] = "no-store"    # router was down: retry next time
            return result
    return remember(key, result)


async def add_street_route(result, lat, lon):
    """No mapped line reaches a substation, so sketch a likely path. Local lines
    usually run along streets and lanes, but this is a guess, not cable data."""
    try:
        r = await app.state.http.get(STREETS.format(lon, lat, *result["substation"]["coordinates"]),
                                     params={"overview": "full", "geometries": "geojson"})
        r.raise_for_status()
        way = r.json()["routes"][0]
    except (httpx.HTTPError, ValueError, KeyError, IndexError):
        return
    result.update(quality="street", drop=None, drop_m=None, line=None, route_m=round(way["distance"]),
                  route=[[lon, lat], *way["geometry"]["coordinates"], result["substation"]["coordinates"]])


@app.get("/api/search")
async def search(q: str = Query(min_length=3, max_length=200)):
    key = ("search", q.strip().lower())
    if key in cache:
        return cache[key]
    try:
        r = await app.state.http.get(NOMINATIM, params={"q": q, "format": "jsonv2", "countrycodes": "ca,us", "limit": 5})
        r.raise_for_status()
        rows = r.json()
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, "Address search is unavailable right now.")
    return remember(key, [{"name": x["display_name"], "lat": float(x["lat"]), "lon": float(x["lon"])} for x in rows])


app.mount("/", StaticFiles(directory=Path(__file__).parent.parent / "web", html=True))
