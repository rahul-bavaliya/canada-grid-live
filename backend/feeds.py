"""Utility outage feeds. Every utility publishes a different format; each
parser below turns one into the same GeoJSON feature shape.

precision tells the map how exact the location is:
  area   - the utility published an outage polygon
  point  - only a marker position
  region - only a general location: a region name or a cluster of outages
"""
import asyncio
import json
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Awaitable, Callable
from zoneinfo import ZoneInfo

import httpx

REFRESH_S = 25           # browsers poll every 30 s, so each poll gets fresh data
DROP_AFTER_S = 3600      # stop showing outages if a feed is dead for an hour


# Causes where the utility itself says a wire or pole is damaged.
DAMAGE = re.compile(r"\bwires?\b|\bconductor|\bdowned\b|\bline (is )?(down|damage)|\bpoles? (is )?(down|broken|damage)|\bbroken pole", re.I)


def outage(feed, oid, geometry, precision, **p):
    base = dict(id=f"{feed}-{oid}", feed=feed, precision=precision, customers=None,
                customers_text=None, cause=None, status=None, area=None,
                start=None, etr=None, planned=False,
                as_of=None, time_note=None)
    base.update(p)
    base["damage"] = bool(DAMAGE.search(base["cause"] or ""))
    return {"type": "Feature", "geometry": geometry, "properties": base}


def ms_iso(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat() if ms else None


def local_iso(text, tz):
    if not text:
        return None
    return datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=ZoneInfo(tz)).isoformat()


# ---------------------------------------------------------------- BC Hydro
def parse_bchydro(rows):
    out = []
    for r in rows:
        flat = r.get("polygon") or []
        ring = [[flat[i], flat[i + 1]] for i in range(0, len(flat) - 1, 2)]
        if len(ring) >= 3:
            if ring[0] != ring[-1]:
                ring.append(ring[0])
            geom, prec = {"type": "Polygon", "coordinates": [ring]}, "area"
        elif r.get("longitude") is not None and r.get("latitude") is not None:
            geom, prec = {"type": "Point", "coordinates": [r["longitude"], r["latitude"]]}, "point"
        else:
            continue
        place = ", ".join(x for x in (r.get("area"), r.get("municipality")) if x)
        out.append(outage("bchydro", r["id"], geom, prec, customers=r.get("numCustomersOut"),
                          cause=r.get("cause"), status=r.get("crewStatusDescription"), area=place,
                          planned=(r.get("cause") or "").startswith("Planned"),
                          start=ms_iso(r.get("dateOff")),
                          etr=ms_iso(r.get("crewEtr")) if r.get("showEtr") else None))
    return out


async def fetch_bchydro(c):
    return parse_bchydro(await get_json(c, "https://www.bchydro.com/power-outages/app/outages-map-data.json"))


# ------------------------------------------------------------ Hydro-Quebec
HQ_STATUS = {"A": "Work assigned", "L": "Crew at work", "R": "Crew on its way"}


def hq_cause(code):
    if not code:
        return None
    if code in {"21", "22", "24", "25", "26"}:
        return "Weather"
    if code == "51":
        return "Vegetation"
    if code in {"52", "53"}:
        return "Animal"
    if code[0] in "345" and code != "58":
        return "Accident or incident"
    return "Equipment failure"


def parse_hydroquebec(data):
    out = []
    for r in data.get("pannes", []):
        lon, lat = json.loads(r[4])
        # Markers carry no id, so build one that is stable between refreshes.
        out.append(outage("hydroquebec", f"{r[1]}@{lon:.4f},{lat:.4f}".replace(" ", "T"),
                          {"type": "Point", "coordinates": [lon, lat]}, "point",
                          customers=int(r[0]), start=local_iso(r[1], "America/Toronto"),
                          etr=local_iso(r[2], "America/Toronto"), status=HQ_STATUS.get(r[5]),
                          cause=hq_cause(str(r[7] or ""))))
    return out


async def fetch_hydroquebec(c):
    base = "https://pannes.hydroquebec.com/pannes/donnees/v3_0"
    version = str(await get_json(c, f"{base}/bisversion.json"))
    if not version.isdigit():
        raise ValueError("unexpected version file")
    return parse_hydroquebec(await get_json(c, f"{base}/bismarkers{version}.json"))


# ---------------------------------------------------------- Manitoba Hydro
def parse_manitoba(fc):
    out = []
    for f in fc.get("features", []):
        if not f.get("geometry"):
            continue
        p = f["properties"]
        prec = "point" if f["geometry"]["type"] == "Point" else "area"
        out.append(outage("manitoba", p.get("OBJECTID") or f.get("id"), f["geometry"], prec,
                          customers=p.get("NUM_CUST_NOPOWER"), customers_text=p.get("NUM_CUST_NOPOWERTXT"),
                          cause=p.get("CAUSE") or p.get("SUBCAUSE"), status=p.get("CREW_STATUS"),
                          start=_mb_time(p.get("TIME_OF_OUTAGE")), etr=_mb_time(p.get("ETR"))))
    return out


def _mb_time(v):
    return ms_iso(v) if isinstance(v, (int, float)) else None


async def fetch_manitoba(c):
    return parse_manitoba(await get_json(
        c, "https://services2.arcgis.com/QoeQkfdOG126FqSi/arcgis/rest/services/"
           "Manitoba_Hydro_Current_Power_Outages/FeatureServer/0/query"
           "?where=1%3D1&outFields=*&outSR=4326&f=geojson"))


# --------------------------------------------------------------- SaskPower
# SaskPower's JSON gives a region name only, so outages sit on the town.
SK_TOWNS = {
    "regina": (-104.6189, 50.4452), "saskatoon": (-106.6700, 52.1332),
    "prince albert": (-105.7531, 53.2033), "moose jaw": (-105.5349, 50.3916),
    "swift current": (-107.7939, 50.2851), "yorkton": (-102.4628, 51.2139),
    "north battleford": (-108.2861, 52.7575), "estevan": (-102.9861, 49.1392),
    "weyburn": (-103.8511, 49.6608), "lloydminster": (-110.0053, 53.2783),
    "melfort": (-104.6100, 52.8564), "meadow lake": (-108.4347, 54.1242),
    "humboldt": (-105.1231, 52.2019), "kindersley": (-109.1561, 51.4678),
    "la ronge": (-105.2842, 55.1008), "tisdale": (-104.0500, 52.8500),
    "nipawin": (-104.0000, 53.3667), "melville": (-102.8078, 50.9306),
    "rosetown": (-107.9900, 51.5500), "maple creek": (-109.4770, 49.9110),
    "shaunavon": (-108.4167, 49.6500), "assiniboia": (-105.9833, 49.6333),
    "wynyard": (-104.1833, 51.7667), "fort qu'appelle": (-103.7961, 50.7700),
    "carlyle": (-102.2667, 49.6333), "hudson bay": (-102.3833, 52.8500),
    "unity": (-109.1667, 52.4333), "outlook": (-107.0500, 51.5000),
    "watrous": (-105.4667, 51.6833), "creighton": (-101.8900, 54.7560),
}


def parse_saskpower(data):
    out = []
    for r in data.get("Outages") or []:
        name = (r.get("Region") or "").strip()
        xy = SK_TOWNS.get(name.lower())
        alerts = r.get("Alerts") or []
        out.append(outage("saskpower", r["OutageId"],
                          {"type": "Point", "coordinates": list(xy)} if xy else None, "region",
                          area=f"{name} region", planned=r.get("Planned") == "Planned",
                          status=alerts[0].get("Message") if alerts else None))
    return out


async def fetch_saskpower(c):
    return parse_saskpower(await get_json(c, "https://www.saskpower.com/api/sitecore/Content/GetOutageJsonFile"))


# ------------------------------------------------------- Nova Scotia Power
def decode_polyline(s):
    pts, i, lat, lon = [], 0, 0, 0
    while i < len(s):
        vals = []
        for _ in range(2):
            shift = result = 0
            while True:
                b = ord(s[i]) - 63
                i += 1
                result |= (b & 0x1F) << shift
                shift += 5
                if b < 0x20:
                    break
            vals.append(~(result >> 1) if result & 1 else result >> 1)
        lat, lon = lat + vals[0], lon + vals[1]
        pts.append([lon / 1e5, lat / 1e5])
    return pts


def parse_nspower(rows):
    out = []
    for r in rows:
        d, g = r["desc"], r.get("geom") or {}
        if not g.get("p"):
            continue
        lon, lat = decode_polyline(g["p"][0])[0]
        cust = d.get("cust_a") or {}
        val = cust.get("val")
        rings = [decode_polyline(a) for a in g.get("a", [])]
        rings = [x if x[0] == x[-1] else x + [x[0]] for x in rings if len(x) >= 3]
        geom = ({"type": "MultiPolygon", "coordinates": [[x] for x in rings]} if rings
                else {"type": "Point", "coordinates": [lon, lat]})
        # Ids are renumbered on every scrape, so key on place + start time.
        out.append(outage("nspower", f"{lon:.5f},{lat:.5f}@{d.get('start') or 'group'}", geom,
                          "region" if d.get("cluster") else "area" if rings else "point", customers=val,
                          customers_text=f"Fewer than {val + 1}" if cust.get("masked") and val else None,
                          cause=d.get("cause"), start=_ns_time(d.get("start")), etr=_ns_time(d.get("etr")),
                          status="Group of nearby outages" if d.get("cluster") else None))
    return out


def _ns_time(t):
    try:
        return datetime.strptime(t, "%Y-%m-%dT%H:%M:%S%z").isoformat()
    except (TypeError, ValueError):
        return None      # the feed uses text such as "ETR-NULL" when unknown


async def fetch_nspower(c):
    # Public 10-minute mirror of Nova Scotia Power's outage map.
    return parse_nspower(await get_json(
        c, "https://raw.githubusercontent.com/danp/nspoweroutages/main/data/outages.json"))


# ---------------------------------------------------------------- registry
async def get_json(c, url):
    r = await c.get(url)
    r.raise_for_status()
    return r.json()


@dataclass
class Feed:
    id: str
    name: str
    province: str
    fetch: Callable[[httpx.AsyncClient], Awaitable[list]]
    features: list = field(default_factory=list)
    every: int = 0           # extra seconds between checks for slow or heavy feeds
    tried: float = 0
    ok: bool = False
    updated: float = 0
    error: str | None = None


FEEDS = [
    Feed("bchydro", "BC Hydro", "British Columbia", fetch_bchydro),
    Feed("saskpower", "SaskPower", "Saskatchewan", fetch_saskpower),
    Feed("manitoba", "Manitoba Hydro", "Manitoba", fetch_manitoba),
    Feed("hydroquebec", "Hydro-Québec", "Quebec", fetch_hydroquebec),
    Feed("nspower", "Nova Scotia Power", "Nova Scotia", fetch_nspower),
]


STALE_S = 6 * 3600       # a utility's data this old is shown but not counted as current


def upcoming(f, now):
    """Planned work that has not started yet is not an outage."""
    start = f["properties"]["start"]
    return bool(start) and datetime.fromisoformat(start).timestamp() > now + 600


def feed_row(f, now):
    as_of = max((x["properties"]["as_of"] for x in f.features if x["properties"]["as_of"]), default=None)
    later = sum(upcoming(x, now) for x in f.features)
    return dict(id=f.id, name=f.name, province=f.province, ok=f.ok, error=f.error, updated=f.updated or None,
                count=len(f.features) - later, upcoming=later, as_of=as_of,
                stale=bool(as_of) and now - datetime.fromisoformat(as_of).timestamp() > STALE_S)


class Store:
    def __init__(self, feeds=FEEDS):
        self.feeds, self.checked, self.lock = feeds, 0.0, asyncio.Lock()

    async def _one(self, client, f):
        if time.time() - f.tried < f.every:
            return
        f.tried = time.time()
        try:
            f.features = await asyncio.wait_for(f.fetch(client), 18)
            f.ok, f.updated, f.error = True, time.time(), None
        except Exception as e:                       # one bad feed must not hide the rest
            f.ok, f.error = False, type(e).__name__
            if time.time() - f.updated > DROP_AFTER_S:
                f.features = []

    async def snapshot(self, client):
        async with self.lock:
            if time.time() - self.checked > REFRESH_S:
                await asyncio.gather(*(self._one(client, f) for f in self.feeds))
                self.checked = time.time()
        now = time.time()
        return {
            "type": "FeatureCollection",
            "checked": self.checked,
            "features": [x for f in self.feeds for x in f.features if not upcoming(x, now)],
            "feeds": [feed_row(f, now) for f in self.feeds],
        }
