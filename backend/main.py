from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Query, Response
from fastapi.staticfiles import StaticFiles

from .feeds import Store
from .tiles import fetch_elements
from .trace import trace

# OSM services require a way to identify and reach the app owner.
USER_AGENT = "canada-grid-live/0.1 (+https://github.com/rahul-bavaliya/canada-grid-live)"
STREETS = "https://routing.openstreetmap.de/routed-foot/route/v1/foot/{},{};{},{}"
NOMINATIM = "https://nominatim.openstreetmap.org/search"

store = Store()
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
    # Let the host's CDN share one answer between visitors for 30 s.
    response.headers["Cache-Control"] = "public, max-age=0, s-maxage=30"
    return await store.snapshot(app.state.http)


@app.get("/api/trace")
async def trace_house(response: Response, lat: float = Query(ge=41, le=84), lon: float = Query(ge=-142, le=-52)):
    response.headers["Cache-Control"] = "public, max-age=0, s-maxage=86400"
    key = ("trace", round(lat, 5), round(lon, 5))
    if key in cache:
        return cache[key]
    try:
        result = trace(lat, lon, await fetch_elements(app.state.http, lat, lon))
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
        r = await app.state.http.get(NOMINATIM, params={"q": q, "format": "jsonv2", "countrycodes": "ca", "limit": 5})
        r.raise_for_status()
        rows = r.json()
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, "Address search is unavailable right now.")
    return remember(key, [{"name": x["display_name"], "lat": float(x["lat"]), "lon": float(x["lon"])} for x in rows])


app.mount("/", StaticFiles(directory=Path(__file__).parent.parent / "web", html=True))
