"""Real power lines published by the utilities on their public safety maps.

Saskatchewan and Alberta: "Look Up and Live" overhead line safety maps.
Ontario: the energy board's feeder corridors. Yukon: open data. United States:
the hosting-capacity maps utilities publish for solar and EV planning.
Nova Scotia Power's map is left out: its terms forbid copying without consent.
Queried by map tile, on demand, and cached."""
import asyncio
import hashlib
import math
import re
from dataclasses import dataclass

SK = "https://services2.arcgis.com/nwOWud3N87omtuFQ/arcgis/rest/services/PROD_{}_WFS/FeatureServer/{}"
AB = "https://gisprod-usp.esrimcs.ca/server/rest/services/Hosted/{}/FeatureServer/0"
SK_BOX, AB_BOX = (-110.01, 49.0, -101.36, 60.0), (-120.0, 49.0, -109.99, 60.0)
SK_FIELDS = "OBJECTID,NOMINAL_VOLTAGE,FEEDER_NAME,USAGE,STATUS"
OVERVIEW_Z, DETAIL_Z = 12, 14
MAX_PAGES = 6


@dataclass(frozen=True)
class Source:
    id: str
    owner: str
    kind: str            # transmission | primary | secondary | pole | corridor
    url: str
    box: tuple
    fields: str = ""
    detail_only: bool = False
    probe: tuple = ()    # a (lon, lat) with lines, for the health check


AGOL = "https://services{}.arcgis.com/{}/arcgis/rest/services/{}/FeatureServer/{}"
NGRID = "https://systemdataportal.nationalgrid.com/arcgis/rest/services/{}/MapServer/{}"
EVER = "https://dghostingexternalmapprod.eversource.com/dghosting/rest/services/DG_Hosting_Final/DG_Hosting_{}_Final/MapServer/0"
NY, MA, PHI_BOX = (-79.8, 40.4, -71.8, 45.1), (-73.6, 41.2, -69.9, 42.95), (-77.5, 37.8, -74.0, 40.0)


def _us(sid, owner, url, box, probe, detail=False, fields="", kind="primary"):
    return Source(sid, owner, kind, url, box, fields, detail, probe)


_US = [
    _us("us-pge", "PG&E", AGOL.format(2, "mJaJSax0KPHoCNB6", "DRPComplianceRelProd", 3), (-124.5, 34.8, -118.0, 42.1),
        (-122.27, 37.80), True, "FeederName,voltage_kv"),
    _us("us-pge-n", "PG&E", AGOL.format(2, "mJaJSax0KPHoCNB6", "DRPComplianceRelProd", 4), (-124.5, 34.8, -118.0, 42.1),
        (-122.27, 37.80), True),
    _us("us-pge-t", "PG&E", AGOL.format(2, "mJaJSax0KPHoCNB6", "DRPComplianceRelProd", 5), (-124.5, 34.8, -118.0, 42.1),
        (-122.27, 37.80), kind="transmission"),
    _us("us-coned", "Con Edison", AGOL.format("", "ciPnsNFi1JLWVjva", "CECONY_NodalHCV_Prod", 0), (-74.3, 40.45, -73.5, 41.4), (-73.90, 40.75)),
    _us("us-coned-1", "Con Edison", AGOL.format("", "ciPnsNFi1JLWVjva", "CECONY_NodalHCV_Prod", 1), (-74.3, 40.45, -73.5, 41.4), (-73.90, 40.75), True),
    _us("us-oru", "Orange & Rockland", AGOL.format("", "ciPnsNFi1JLWVjva", "ORU_NodalHCV_Prod", 0), (-74.95, 40.9, -73.85, 41.7), (-74.04, 41.11)),
    _us("us-oru-1", "Orange & Rockland", AGOL.format("", "ciPnsNFi1JLWVjva", "ORU_NodalHCV_Prod", 1), (-74.95, 40.9, -73.85, 41.7), (-74.04, 41.11), True),
    _us("us-cenhud", "Central Hudson", AGOL.format(1, "CEN9MBRF2dIzEmKF", "Hosting_Capacity_Stage3", 0), (-74.8, 41.4, -73.4, 42.6), (-73.92, 41.70)),
    _us("us-nyseg", "NYSEG and RG&E", AGOL.format("", "c0HK6TaWF3mGiNhc", "HostingCapacity_DCirc_NYSEG_RGE", 0), NY, (-77.61, 43.16)),
    _us("us-nyseg-u", "NYSEG and RG&E", AGOL.format("", "c0HK6TaWF3mGiNhc", "HostingCapacity_DCirc_NYSEG_RGE", 1), NY, (-77.61, 43.16), True),
    _us("us-nyseg-1", "NYSEG and RG&E", AGOL.format("", "c0HK6TaWF3mGiNhc", "HostingCapacity_DCirc_NYSEG_RGE", 2), NY, (-77.61, 43.16), True),
    _us("us-nyseg-1u", "NYSEG and RG&E", AGOL.format("", "c0HK6TaWF3mGiNhc", "HostingCapacity_DCirc_NYSEG_RGE", 3), NY, (-77.61, 43.16), True),
    _us("us-ngny", "National Grid", NGRID.format("NYSDP/Hosting_Capacity_Data", 0), NY, (-76.15, 43.05)),
    _us("us-ngny-1", "National Grid", NGRID.format("NYSDP/Hosting_Capacity_Data", 3), NY, (-76.15, 43.05), True),
    _us("us-ngma", "National Grid", NGRID.format("MASDP/MASDP_HostingCapacity", 0), MA, (-71.80, 42.26)),
    _us("us-ngma-1", "National Grid", NGRID.format("MASDP/MASDP_HostingCapacity", 2), MA, (-71.80, 42.26), True),
    _us("us-cmp", "Central Maine Power", AGOL.format("", "c0HK6TaWF3mGiNhc", "CMP_Hosting_Capacity", 0), (-71.1, 43.0, -68.5, 45.8), (-70.26, 43.66)),
    _us("us-cmp-1", "Central Maine Power", AGOL.format("", "c0HK6TaWF3mGiNhc", "CMP_Hosting_Capacity", 1), (-71.1, 43.0, -68.5, 45.8), (-70.26, 43.66), True),
    _us("us-gmp", "Green Mountain Power", "https://maps.gmpvt.com/arcgis/rest/services/CapacityPlanningMap/MapServer/2", (-73.5, 42.7, -71.4, 45.05), (-73.21, 44.44)),
    _us("us-ui", "United Illuminating", AGOL.format(1, "KUQsV0ju95o9UMmS", "UI_DG_HC", 0), (-73.4, 41.1, -72.6, 41.5), (-72.93, 41.31)),
    _us("us-ui-1", "United Illuminating", AGOL.format(1, "KUQsV0ju95o9UMmS", "UI_DG_HC", 1), (-73.4, 41.1, -72.6, 41.5), (-72.93, 41.31), True),
    _us("us-ever-ct", "Eversource", EVER.format("CT"), (-73.75, 40.95, -71.75, 42.1), (-72.68, 41.76)),
    _us("us-ever-ema", "Eversource", EVER.format("EMA"), (-71.6, 41.2, -69.9, 42.7), (-71.06, 42.35)),
    _us("us-ever-wma", "Eversource", EVER.format("WMA"), (-73.6, 42.0, -72.0, 42.8), (-72.59, 42.10)),
    _us("us-ever-nh", "Eversource", EVER.format("NH"), (-72.6, 42.65, -70.6, 45.35), (-71.46, 42.99)),
    _us("us-rie", "Rhode Island Energy", AGOL.format("", "NTSXKyJwdnK9ffCb", "RI_Hosting_Capacity_2025", 0), (-71.95, 41.1, -71.1, 42.05), (-71.41, 41.82)),
    _us("us-rie-1", "Rhode Island Energy", AGOL.format("", "NTSXKyJwdnK9ffCb", "RI_Hosting_Capacity_2025", 4), (-71.95, 41.1, -71.1, 42.05), (-71.41, 41.82), True),
    _us("us-pepco", "Pepco", AGOL.format(3, "agWTKEK7X5K1Bx7o", "PHI_Hosting_Capacity_Public", 0), PHI_BOX, (-77.02, 38.93)),
    _us("us-pepco-1", "Pepco", AGOL.format(3, "agWTKEK7X5K1Bx7o", "PHI_Hosting_Capacity_Public", 1), PHI_BOX, (-77.02, 38.93), True),
    _us("us-dpl", "Delmarva Power", AGOL.format(3, "agWTKEK7X5K1Bx7o", "PHI_Hosting_Capacity_Public", 2), PHI_BOX, (-75.55, 39.74)),
    _us("us-dpl-1", "Delmarva Power", AGOL.format(3, "agWTKEK7X5K1Bx7o", "PHI_Hosting_Capacity_Public", 3), PHI_BOX, (-75.55, 39.74), True),
    _us("us-ace", "Atlantic City Electric", AGOL.format(3, "agWTKEK7X5K1Bx7o", "PHI_Hosting_Capacity_Public", 4), PHI_BOX, (-74.45, 39.36)),
    _us("us-ace-1", "Atlantic City Electric", AGOL.format(3, "agWTKEK7X5K1Bx7o", "PHI_Hosting_Capacity_Public", 5), PHI_BOX, (-74.45, 39.36), True),
    _us("us-dom", "Dominion Energy", AGOL.format("", "DmE6Z8jKWf8lv84J", "Primary_Hosting_Capacity_Available_EB", 6), (-80.4, 35.5, -75.4, 39.35), (-77.45, 37.56)),
    _us("us-avista", "Avista", AGOL.format(3, "WlYQgAChrqj0tuQi", "DER_Hosting_Capacity_PRD", 0), (-119.5, 45.3, -114.2, 49.05), (-117.41, 47.67)),
]


def _ab(sid, owner, kind, name):
    return Source(sid, owner, kind, AB.format(name), AB_BOX)


SK_PRIMARY = Source("sk-p", "SaskPower", "primary", SK.format("Overhead_Primary", 555), SK_BOX, SK_FIELDS)
SK_SECONDARY = Source("sk-s", "SaskPower", "secondary", SK.format("Overhead_Secondary", 7), SK_BOX, SK_FIELDS, True)
SOURCES = [
    Source("sk-t", "SaskPower", "transmission", SK.format("Transmission", 5), SK_BOX, SK_FIELDS),
    SK_PRIMARY, SK_SECONDARY,
    Source("sk-o", "SaskPower", "pole", SK.format("Power_Pole", 0), SK_BOX, "OBJECTID", True),
    _ab("ab-fortis", "FortisAlberta", "primary", "FortisAlberta_Overhead_Lines_To_be_Verified"),
    _ab("ab-atco", "ATCO", "primary", "ATCO_Distribution_Conductors_lines__To_be_Verified"),
    _ab("ab-atco-t", "ATCO", "transmission", "ATCO_Transmission_Conductors_lines__To_be_Verified"),
    _ab("ab-epcor", "EPCOR", "primary", "EPCOR_DISTRIBUTION_lines__To_be_Verified"),
    _ab("ab-epcor-t", "EPCOR", "transmission", "EPCOR_TRANSMISSION_lines__To_be_Verified"),
    _ab("ab-enmax", "ENMAX", "primary", "ENMAX_OVERHEAD"),
    _ab("ab-reddeer", "City of Red Deer", "primary", "City_of_Red_Deer_Overhead_Lines"),
    _ab("ab-leth", "City of Lethbridge", "primary", "Distribution_LethElectric"),
    _ab("ab-leth-t", "City of Lethbridge", "transmission", "Transmission_LethElectric_polyline"),
    _ab("ab-mh", "City of Medicine Hat", "primary", "City_of_Medicine_Hat_Overhead_Conductors"),
    _ab("ab-mh-t", "City of Medicine Hat", "transmission", "City_of_Medcine_Hat_Overhead_Transmission_Conductors"),
    _ab("ab-brp", "Battle River Power Coop", "primary", "Battle_River_Power_Co_Op_Overhead_Lines__To_be_Verified"),
    Source("on-oeb", "Ontario distributors", "corridor",
           "https://oeb.planview.ca/Ontario-capacity-map/server/rest/services/OEB/OEB_Available_Capacity/FeatureServer/0",
           (-95.2, 41.6, -74.3, 56.9), "ldc_name,feeder_ltl_voltage_3ph,configuration", probe=(-79.395, 43.70)),
    Source("yt-yec", "Yukon Energy", "primary",
           "https://mapservices.gov.yk.ca/arcgis/rest/services/GeoYukon/GY_UtilitiesCommunications/MapServer/11",
           (-141.0, 60.0, -123.8, 69.7), probe=(-139.40, 64.05)),
    *_US,
]


def overlaps(a, b):
    return a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]


def tile_box(z, x, y):
    n = 2 ** z
    lat = lambda t: math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * t / n))))
    return x / n * 360 - 180, lat(y + 1), (x + 1) / n * 360 - 180, lat(y)


def kilovolts(text):
    m = re.fullmatch(r"\s*([\d.]+)\s*(K?)V\s*", text or "", re.I)
    v = float(m[1]) / (1 if m[2] else 1000) if m else 0
    return round(v, 2) or None      # the feed uses "0 V" for unknown


def to_feature(src, row):
    a, g = row.get("attributes") or {}, row.get("geometry") or {}
    if a.get("STATUS") not in (None, "Existing"):
        return None
    if src.kind == "corridor":
        rings = [[[round(c[0], 6), round(c[1], 6)] for c in r] for r in g.get("rings", []) if len(r) > 3]
        geom = {"type": "Polygon", "coordinates": rings} if rings else None
    elif src.kind == "pole":
        geom = {"type": "Point", "coordinates": [round(g["x"], 6), round(g["y"], 6)]} if "x" in g else None
    else:
        paths = [[[round(c[0], 6), round(c[1], 6)] for c in p] for p in g.get("paths", []) if len(p) > 1]
        geom = {"type": "MultiLineString", "coordinates": paths} if paths else None
    if not geom:
        return None
    # Services name their id field differently, so key on the shape itself.
    oid = a.get("OBJECTID") or hashlib.md5(repr(geom["coordinates"]).encode()).hexdigest()[:12]
    props = {"id": f"{src.id}-{oid}", "owner": a.get("ldc_name") or src.owner,
             "kind": "service" if src.kind == "secondary" and a.get("USAGE") == "Service" else src.kind,
             "voltage": kilovolts(a.get("NOMINAL_VOLTAGE")) or a.get("voltage_kv") or a.get("feeder_ltl_voltage_3ph"),
             "feeder": a.get("FEEDER_NAME") or a.get("FeederName"), "build": a.get("configuration")}
    return {"type": "Feature", "geometry": geom, "properties": {k: v for k, v in props.items() if v is not None}}


async def query(client, src, box=None, where="1=1"):
    """All features of one layer in a box. Returns (features, complete)."""
    params = {"where": where, "outSR": 4326, "geometryPrecision": 6, "returnGeometry": "true", "f": "json"}
    if src.fields:
        params["outFields"] = src.fields
    if box:
        params |= {"geometry": ",".join(f"{v:.6f}" for v in box), "geometryType": "esriGeometryEnvelope",
                   "inSR": 4326, "spatialRel": "esriSpatialRelIntersects"}
    out, seen = [], 0
    for page in range(MAX_PAGES):
        r = await client.get(src.url + "/query", params=params | ({"resultOffset": seen} if seen else {}), timeout=25)
        r.raise_for_status()
        data = r.json()
        if "error" in data:
            if page:                    # older servers cannot page: keep the first batch
                return out, False
            raise ValueError(data["error"].get("message") or "query failed")
        out += [f for f in (to_feature(src, x) for x in data.get("features", [])) if f]
        seen += len(data.get("features", []))
        if not data.get("exceededTransferLimit"):
            return out, True
    return out, False


async def fetch_tile(client, z, x, y):
    box = tile_box(z, x, y)
    use = [s for s in SOURCES if overlaps(s.box, box) and (z == DETAIL_Z or not s.detail_only)]
    results = await asyncio.gather(*(query(client, s, box) for s in use), return_exceptions=True)
    features, complete, failed = [], True, []
    for s, r in zip(use, results):
        if isinstance(r, Exception):
            failed.append(s.owner)
        else:
            features += r[0]
            complete &= r[1]
    return {"type": "FeatureCollection", "features": features, "covered": bool(use),
            "complete": complete and not failed, "failed": sorted(set(failed))}


async def check_sources(client):
    """Ask every source for lines around a known spot. Used by /api/sources."""
    async def one(s):
        lon, lat = s.probe
        row = {"id": s.id, "owner": s.owner, "kind": s.kind, "box": s.box}
        try:
            feats, _ = await query(client, s, (lon - 0.006, lat - 0.004, lon + 0.006, lat + 0.004))
            return {**row, "ok": bool(feats), "lines": len(feats)}
        except Exception as e:
            return {**row, "ok": False, "error": f"{type(e).__name__}: {e}"[:120]}
    return await asyncio.gather(*(one(s) for s in SOURCES if s.probe))


# ------------------------------------------------------------- house lookup
SERVICE_M, NEAR_M = 40, 250


def _nearest(lat, lon, features):
    """(metres, foot point, feature) of the closest line."""
    kx, ky = 111320 * math.cos(math.radians(lat)), 110540
    best = None
    for f in features:
        for path in f["geometry"]["coordinates"]:
            pts = [((c[0] - lon) * kx, (c[1] - lat) * ky) for c in path]
            for (ax, ay), (bx, by) in zip(pts, pts[1:]):
                dx, dy = bx - ax, by - ay
                l2 = dx * dx + dy * dy
                t = max(0, min(1, -(ax * dx + ay * dy) / l2)) if l2 else 0
                px, py = ax + t * dx, ay + t * dy
                d = math.hypot(px, py)
                if best is None or d < best[0]:
                    best = (d, [lon + px / kx, lat + py / ky], f)
    return best


def _metres(a, b):
    return math.hypot((a[0] - b[0]) * 111320 * math.cos(math.radians(a[1])), (a[1] - b[1]) * 110540)


def _around(lat, lon, m):
    dx, dy = m / (111320 * math.cos(math.radians(lat))), m / 110540
    return lon - dx, lat - dy, lon + dx, lat + dy


async def house_connection(client, lat, lon, substations):
    """The published line feeding a house, or None outside covered provinces."""
    box = _around(lat, lon, NEAR_M)
    use = [s for s in SOURCES if overlaps(s.box, box) and s.kind in ("primary", "secondary")]
    if not use:
        return None
    found = await asyncio.gather(*(query(client, s, box) for s in use), return_exceptions=True)
    if any(isinstance(r, Exception) for r in found if r) and not any(r[0] for r in found if not isinstance(r, Exception)):
        raise ValueError("utility map unavailable")
    near = [f for r in found if not isinstance(r, Exception) for f in r[0]]
    house = [lon, lat]
    none = {"drop": None, "drop_m": None, "drop_real": False, "line": None, "route": None, "route_m": None,
            "feeder": None, "substation": None}

    # A published service wire that ends at the building.
    service = None
    for f in near:
        if f["properties"]["kind"] == "service":
            path = f["geometry"]["coordinates"][0]
            for ends in (path, path[::-1]):
                d = _metres(house, ends[0])
                if d <= SERVICE_M and (service is None or d < service[0]):
                    service = (d, ends)
    at = service[1][-1] if service else house
    primary = _nearest(at[1], at[0], [f for f in near if f["properties"]["kind"] == "primary"])
    hit = primary or _nearest(lat, lon, near)
    if not hit or (not service and _nearest(lat, lon, near)[0] > NEAR_M):
        # Only SaskPower's map is complete enough to read "nothing here" as buried.
        return {**none, "quality": "underground"} if any(s.owner == "SaskPower" for s in use) else None
    if service:
        drop, real = service[1], True
    else:
        drop, real = [house, _nearest(lat, lon, near)[1]], False
    p = hit[2]["properties"]
    out = {**none, "quality": "official", "drop": drop, "drop_real": real,
           "drop_m": round(sum(_metres(a, b) for a, b in zip(drop, drop[1:]))),
           "line": {"name": f"Feeder {p['feeder']}" if p.get("feeder") else None, "operator": p["owner"],
                    "voltage": str(round(p["voltage"] * 1000)) if p.get("voltage") else None}}

    name = p.get("feeder")
    if name and re.fullmatch(r"[\w .#/-]{1,50}", name):
        try:
            feats, _ = await query(client, SK_PRIMARY, where=f"FEEDER_NAME='{name}'")
        except Exception:
            feats = []
        parts = [path for f in feats for path in f["geometry"]["coordinates"]]
        out["feeder"] = parts or None
        best = min(((_metres(s["coordinates"], c), i) for i, s in enumerate(substations) for q in parts for c in q),
                   default=None)
        if best and best[0] <= 200:
            out["substation"] = substations[best[1]]
    return out
