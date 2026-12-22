"""Outage feeds for the remaining provinces and the United States. Each fetch_*
returns the same GeoJSON features as feeds.py."""
import asyncio
import json
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from .feeds import Feed, decode_polyline, get_json, ms_iso, outage

UTC = timezone.utc


def when(text, tz="UTC", fmt=None):
    """ISO or formatted text to ISO with offset; None when unknown."""
    if not text:
        return None
    try:
        t = datetime.strptime(text.strip(), fmt) if fmt else datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (t if t.tzinfo else t.replace(tzinfo=ZoneInfo(tz))).isoformat()


def whole(v):
    m = re.search(r"\d[\d,]*", str(v if v is not None else ""))
    return int(m[0].replace(",", "")) if m else None


def point(lon, lat):
    return {"type": "Point", "coordinates": [float(lon), float(lat)]}


def shape(g):
    return "point" if g["type"] == "Point" else "area"


async def layer(c, url):
    data = await get_json(c, f"{url}/query?where=1%3D1&outFields=*&outSR=4326&geometryPrecision=5&f=geojson")
    if "error" in data:
        raise ValueError(data["error"].get("message"))
    return [f for f in data.get("features", []) if f.get("geometry")]


# ------------------------------------------------------------------- Alberta
def parse_enmax(rows):
    return [outage("enmax", o.get("incidentID") or f"{o['longitude']},{o['latitude']}", point(o["longitude"], o["latitude"]), "point",
                   customers=o.get("customersAffected"), cause=o.get("outageCause"), status=(o.get("status") or "").strip() or None,
                   area=o.get("areasAffected"),
                   start=when(o.get("outageStart"), "America/Edmonton"), etr=when(o.get("estimatedRestoration"), "America/Edmonton"),
                   planned=bool(o.get("isPlanned")) or str(o.get("outageType", "")).lower() == "planned")
            for o in rows if o.get("longitude") and o.get("latitude") and o.get("state") != "closed"]


async def fetch_enmax(c):
    return parse_enmax(await get_json(c, "https://powerservices.enmax.com/api/outage?type=Current"))


def parse_fortisalberta(data):
    out = []
    for f in data.get("features", []):
        p = f["properties"]          # times carry no zone but are UTC
        out.append(outage("fortisalberta", p.get("Number"), point(*f["geometry"]["coordinates"][:2]), "point",
                          customers=p.get("CustomersAffected"), cause=p.get("Reason"), status=p.get("Status"),
                          start=when(p.get("OutageStart")), etr=when(p.get("EstimatedRestore")), planned=bool(p.get("IsPlanned"))))
    return out


async def fetch_fortisalberta(c):
    return parse_fortisalberta(await get_json(
        c, "https://fortisalberta.azure-api.net/outages/markers?north=61&south=48&east=-109&west=-121"))


async def fetch_epcor(c):
    rows = await layer(c, "https://services6.arcgis.com/Ji2rusuWXDFSqNsP/ArcGIS/rest/services/ocps_prod_av/FeatureServer/0")
    return [outage("epcor", f.get("id"), f["geometry"], shape(f["geometry"]), customers=whole(p.get("affcusts")), cause=p.get("cause"),
                   area=p.get("nbhoods"), start=when(p.get("faulted"), "America/Edmonton"), etr=when(p.get("estresto"), "America/Edmonton"))
            for f in rows for p in [f["properties"]]]


# ---------------------------------------------------------- British Columbia
def parse_oms(xml, feed="fortisbc", tz="America/Vancouver"):
    out = []
    for case in re.findall(r"<OMSCASES>(.*?)</OMSCASES>", xml, re.S):
        v = dict(re.findall(r"<(\w+)>(.*?)</\1>", case, re.S))
        if not v.get("AVGLONG") or not v.get("AVGLAT"):
            continue
        fmt = "%Y-%m-%d %I:%M %p"
        out.append(outage(feed, v.get("CASENUM") or f"{v['AVGLONG']},{v['AVGLAT']}", point(v["AVGLONG"], v["AVGLAT"]), "point",
                          customers=whole(v.get("CURCUST")), cause=v.get("DESC_CAUSE"), planned=v.get("PLANNED") == "1",
                          start=when(v.get("OUTTIME"), tz, fmt), etr=when(v.get("RESTORETIM"), tz, fmt)))
    return out


async def fetch_fortisbc(c):
    r = await c.post("https://outages.fortisbc.com/Outages/Home/UpdatePushpin", headers={"X-Requested-With": "XMLHttpRequest"})
    r.raise_for_status()
    return parse_oms(r.text)


# ------------------------------------------------------------------- Ontario
def tile_keys(box, z):
    import math
    n = 2 ** z
    tx = lambda lon: min(n - 1, int((lon + 180) / 360 * n))
    ty = lambda lat: min(n - 1, int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n))
    return ["".join(str(((x >> i) & 1) + 2 * ((y >> i) & 1)) for i in range(z - 1, -1, -1))
            for x in range(tx(box[0]), tx(box[2]) + 1) for y in range(ty(box[3]), ty(box[1]) + 1)]


def english(v):
    return v.get("EN-US") if isinstance(v, dict) else v


def parse_kubra(items, feed):
    out = []
    for item in items:
        d, p = item.get("desc") or {}, ((item.get("geom") or {}).get("p") or [None])[0]
        if not p:
            continue
        lon, lat = decode_polyline(p)[0]
        c = d.get("cust_a") or {}
        out.append(outage(feed, f"{lon:.5f},{lat:.5f}", point(lon, lat), "region" if d.get("cluster") else "point",
                          customers=c.get("val"), customers_text=f"Fewer than {c['val'] + 1}" if c.get("masked") and c.get("val") else None,
                          cause=english(d.get("cause")), start=when(d.get("start_time")), etr=when(d.get("etr")),
                          status="Group of nearby outages" if d.get("cluster") else english(d.get("crew_status"))))
    return out


def kubra(feed, center, view, box, start_zoom, budget=90):
    """KUBRA storm centres publish quadkey tiles. Clusters are opened until they
    split or the request budget runs out; unopened ones stay as groups."""
    base = f"https://kubra.io/stormcenter/api/v1/stormcenters/{center}/views/{view}/"
    memo = {}

    async def fetch(c):
        state = await get_json(c, base + "currentState?preview=false")
        path = state["data"]["cluster_interval_generation_data"]
        if memo.get("path") == path:                       # same published interval: nothing new
            return memo["features"]
        cfg = await get_json(c, f"{base}configuration/{state['stormcenterDeploymentId']}?preview=false")
        layers = []

        def walk(v):
            if isinstance(v, dict):
                if v.get("type") == "CLUSTER_LAYER_V2" and "planned" not in str(v.get("layerName", "")).lower():
                    layers.append(v["id"])
                for x in v.values():
                    walk(x)
            elif isinstance(v, list):
                for x in v:
                    walk(x)
        walk(cfg)

        async def tile(k):
            r = await c.get(f"https://kubra.io/{path.replace('{qkh}', k[-3:][::-1])}/public/{layers[0]}/{k}.json")
            return k, r.json().get("file_data", []) if r.status_code == 200 else []

        queue, items, groups, left = tile_keys(box, start_zoom), {}, {}, budget
        while queue and left > 0:
            batch, queue = queue[:min(20, left)], queue[min(20, left):]
            left -= len(batch)
            for k, rows in await asyncio.gather(*(tile(k) for k in batch)):
                groups.pop(k[:-1], None)
                for it in rows:
                    if (it.get("desc") or {}).get("cluster") and len(k) < 12:
                        groups.setdefault(k, []).append(it)
                    else:
                        items.setdefault(json.dumps(it.get("geom")), it)
                if k in groups:
                    queue += [k + d for d in "0123"]
        found = parse_kubra(list(items.values()) + [i for g in groups.values() for i in g], feed)
        memo.update(path=path, features=found)
        return found
    return fetch


async def fetch_alectra(c):
    rows = await layer(c, "https://services8.arcgis.com/BiisLrqUuQvkdMCP/arcgis/rest/services/DEV_Outage_Layers/FeatureServer/1")
    return [outage("alectra", f.get("id"), f["geometry"], shape(f["geometry"]), customers=p.get("CURCUST"), cause=p.get("OutageCausePublic"),
                   start=ms_iso(p.get("OutageTime")), etr=ms_iso(p.get("EstRestoreTime")))
            for f in rows for p in [f["properties"]] if p.get("ShowOnMap") != 0]


# ------------------------------------------------------------------ Atlantic
def parse_nbpower(rows):
    """One row per transformer without power; join them by incident."""
    by = defaultdict(list)
    for f in rows:
        by[f["properties"].get("Incident_ID")].append((*f["geometry"]["coordinates"][:2], f["properties"].get("CustEff") or 0))
    return [outage("nbpower", k, point(sum(r[0] for r in v) / len(v), sum(r[1] for r in v) / len(v)), "point",
                   customers=sum(r[2] for r in v) or None) for k, v in by.items()]


async def fetch_nbpower(c):
    return parse_nbpower(await layer(
        c, "https://services1.arcgis.com/nXhKU3TMjpIZsCx0/arcgis/rest/services/PublicOutageFC_Prod/FeatureServer/7"))


async def fetch_maritime(c):
    rows = await layer(c, "https://services.arcgis.com/IUHS0rm95L1JaTkq/arcgis/rest/services/PublicOutageRT_PROD/FeatureServer/2")
    seen = {}
    for f in rows:
        p = f["properties"]
        seen.setdefault(p.get("outage_id"), outage(
            "maritime", p.get("outage_id"), f["geometry"], shape(f["geometry"]), customers=p.get("customers_out"),
            cause=p.get("public_job_cause_desc"), status=p.get("public_crew_status_desc"),
            etr=ms_iso(p.get("calc_job_est_completion_date") or p.get("job_est_completion_date")),
            planned="planned" in str(p.get("outage_type", "")).lower()))
    return list(seen.values())


async def fetch_nfpower(c):
    rows = await layer(c, "https://services1.arcgis.com/X4jBywOcHsB7HKqU/arcgis/rest/services/Public_Outage_Map_Prod/FeatureServer/0")
    return [outage("nfpower", f.get("id"), f["geometry"], shape(f["geometry"]), customers=p.get("CUSTOMER_COUNT"), cause=p.get("CAUSE"),
                   status=p.get("CREW_STATUS"), area=p.get("POLYGONS_AFFECTED"), start=ms_iso(p.get("TIME_OUTAGE")),
                   etr=ms_iso(p.get("TIME_RESTORED_EST"))) for f in rows for p in [f["properties"]]]


async def fetch_nlhydro(c):
    rows = await get_json(c, "https://my.nlhydro.com/outage/json/GetOutageSummery_C.json")
    return [outage("nlhydro", o.get("Outageid") or i, point(o["OutageLongitude"], o["OutageLatitude"]), "point",
                   customers=o.get("CustomerAffected"), cause=o.get("Title"), status=o.get("STATUS"),
                   start=when(o.get("OutagedateDB"), "America/St_Johns"), etr=when(o.get("RestorationdateDB"), "America/St_Johns"))
            for i, o in enumerate(rows) if o.get("OutageLongitude") and o.get("OutageLatitude")]


# ------------------------------------------------------------- United States
CALOES = ("PACIFIC GAS", "SOUTHERN CALIFORNIA EDISON", "SAN DIEGO GAS", "SACRAMENTO MUN")


def parse_odin(rows, now=None):
    """Oak Ridge's national feed: incidents by county. Totals per utility and
    county, placed at the county centre. Skips rows long past their restore time
    and utilities that have a more exact feed of their own."""
    now, by = now or datetime.now(UTC), {}
    for r in rows:
        name = (r.get("name") or "").rsplit(",", 1)[0]
        if not r.get("centroid") or name.upper().startswith(CALOES) or name.upper().startswith("DUKE ENERGY"):
            continue
        ert = r.get("estimatedrestorationtime")
        try:
            ert = json.loads(ert).get("ert") if isinstance(ert, str) and ert.startswith("{") else ert
        except ValueError:
            ert = None
        ert, start = when(ert), when(r.get("reportedstarttime"))
        if (ert and datetime.fromisoformat(ert) < now - timedelta(days=1)) or \
           (start and datetime.fromisoformat(start) < now - timedelta(days=30)):
            continue
        g = by.setdefault((name, r.get("communitydescriptor")), {"n": 0, "customers": 0, "start": start, "causes": set(), "r": r, "name": name})
        g["n"] += 1
        g["customers"] += r.get("metersaffected") or 0
        g["start"] = min(filter(None, (g["start"], start)), default=None)
        if r.get("cause"):
            g["causes"].add(r["cause"])
    return [outage("odin", f"{name}-{fips}", point(g["r"]["centroid"]["lon"], g["r"]["centroid"]["lat"]), "region",
                   customers=g["customers"], utility=name.title(), area=f"{g['r'].get('county')} County, {g['r'].get('state')}",
                   cause=next(iter(g["causes"])) if len(g["causes"]) == 1 else None, start=g["start"],
                   status=f"{g['n']} outages in this county" if g["n"] > 1 else None) for (name, fips), g in by.items()]


async def fetch_odin(c):
    return parse_odin(await get_json(
        c, "https://openenergyhub.ornl.gov/api/explore/v2.1/catalog/datasets/odin-real-time-outages-county/exports/json"
           "?select=name,cause,communitydescriptor,metersaffected,reportedstarttime,estimatedrestorationtime,county,state,centroid"))


async def fetch_california(c):
    url = "https://services.arcgis.com/BLN4oKB0N1YSgvY8/arcgis/rest/services/Power_Outages_(View)/FeatureServer/0"
    rows, info = await asyncio.gather(layer(c, url), get_json(c, url + "?f=json"))
    as_of = ms_iso((info.get("editingInfo") or {}).get("dataLastEditDate"))     # the state's copy sometimes stalls
    return [outage("california", p.get("IncidentId") or f.get("id"), f["geometry"], "point", customers=p.get("ImpactedCustomers"),
                   cause=p.get("Cause"), utility=p.get("UtilityCompany"), area=f"{p['County']} County" if p.get("County") else None,
                   start=ms_iso(p.get("StartDate")), etr=ms_iso(p.get("EstimatedRestoreDate")),
                   planned=str(p.get("OutageType", "")).lower() == "planned", as_of=as_of)
            for f in rows for p in [f["properties"]] if str(p.get("OutageStatus", "Active")).lower() == "active"]


async def fetch_duke(c):
    rows = await layer(c, "https://services3.arcgis.com/oX5r75R7mapdoI2F/ArcGIS/rest/services/Duke_Energy_Distribution_Outages_Public/FeatureServer/0")
    return [outage("duke", f"{f['geometry']['coordinates'][0]},{f['geometry']['coordinates'][1]}", f["geometry"], "point",
                   customers=whole(p.get("AFFECTED_CUSTOMERS")), cause=p.get("CAUSE"), status=p.get("CREW_STATUS"),
                   start=when(p.get("START_TIME")), etr=when(p.get("ETR")), as_of=ms_iso(p.get("last_edited_date")),
                   # Eastern time would put the newest reports in the future, so the text is read as UTC.
                   time_note="Duke does not state a time zone. Times are read as UTC and may be off by a few hours.") for f in rows for p in [f["properties"]]]


MORE_FEEDS = [
    Feed("fortisbc", "FortisBC", "British Columbia", fetch_fortisbc),
    Feed("enmax", "ENMAX", "Alberta", fetch_enmax),
    Feed("epcor", "EPCOR", "Alberta", fetch_epcor),
    Feed("fortisalberta", "FortisAlberta", "Alberta", fetch_fortisalberta),
    Feed("hydroone", "Hydro One", "Ontario", kubra("hydroone", "b8d8094c-3809-49e5-bf8b-1ddd27f6e12d",
         "5c2283d7-eff9-4f7e-966b-3afd90d8a6b9", (-95.2, 41.6, -74.3, 56.9), 6), every=240),
    Feed("torontohydro", "Toronto Hydro", "Ontario", kubra("torontohydro", "c3ecf8d4-47fb-4846-9070-70cb83d5368d",
         "b7626c3d-feea-40d6-ae65-944aa67ffeea", (-79.65, 43.58, -79.1, 43.86), 8, 40), every=240),
    Feed("hydroottawa", "Hydro Ottawa", "Ontario", kubra("hydroottawa", "75aa35eb-53c1-42e0-b705-d8abcf71334a",
         "671ab4e4-6e66-453f-9179-040b44c3f155", (-76.4, 44.95, -75.2, 45.55), 8, 40), every=240),
    Feed("alectra", "Alectra", "Ontario", fetch_alectra),
    Feed("nbpower", "NB Power", "New Brunswick", fetch_nbpower),
    Feed("maritime", "Maritime Electric", "Prince Edward Island", fetch_maritime),
    Feed("nfpower", "Newfoundland Power", "Newfoundland and Labrador", fetch_nfpower),
    Feed("nlhydro", "NL Hydro", "Newfoundland and Labrador", fetch_nlhydro),
    Feed("california", "California utilities", "California", fetch_california, every=120),
    Feed("duke", "Duke Energy", "United States", fetch_duke, every=120),
    Feed("odin", "Other US utilities (ODIN)", "United States", fetch_odin, every=120),
]
