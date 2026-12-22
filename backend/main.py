from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Query, Response
from fastapi.staticfiles import StaticFiles

from .feeds import Store
from .trace import overpass_query, trace

# OSM services require a way to identify and reach the app owner.
USER_AGENT = "canada-grid-live/0.1 (+https://github.com/rahul-bavaliya/canada-grid-live)"
OVERPASS = "https://overpass-api.de/api/interpreter"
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
        r = await app.state.http.post(OVERPASS, data={"data": overpass_query(lat, lon)}, timeout=50)
        r.raise_for_status()
        elements = r.json()["elements"]
    except (httpx.HTTPError, ValueError, KeyError):
        raise HTTPException(502, "The OpenStreetMap line service is busy. Try again in a minute.")
    return remember(key, trace(lat, lon, elements))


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
