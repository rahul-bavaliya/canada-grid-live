"""Real power lines published by the utilities on their public safety maps.

Saskatchewan: SaskPower "Look Up and Live". Alberta: Utility Safety Partners
"Look Up and Live". Both show overhead lines only; underground cables are not
published. Queried by map tile, on demand, and cached."""
import asyncio
import math
import re
from dataclasses import dataclass

SK = "https://services2.arcgis.com/nwOWud3N87omtuFQ/arcgis/rest/services/PROD_{}_WFS/FeatureServer/{}"
AB = "https://gisprod-usp.esrimcs.ca/server/rest/services/Hosted/{}/FeatureServer/0"
SK_BOX, AB_BOX = (-110.01, 49.0, -101.36, 60.0), (-120.0, 49.0, -109.99, 60.0)
SK_FIELDS = "OBJECTID,NOMINAL_VOLTAGE,FEEDER_NAME,USAGE,STATUS"
OVERVIEW_Z, DETAIL_Z = 12, 14
PAGE, MAX_PAGES = 2000, 6


@dataclass(frozen=True)
class Source:
    id: str
    owner: str
    kind: str            # transmission | primary | secondary | pole
    url: str
    box: tuple
    fields: str = "fid"
    detail_only: bool = False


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
    if src.kind == "pole":
        geom = {"type": "Point", "coordinates": [round(g["x"], 6), round(g["y"], 6)]} if "x" in g else None
    else:
        paths = [[[round(c[0], 6), round(c[1], 6)] for c in p] for p in g.get("paths", []) if len(p) > 1]
        geom = {"type": "MultiLineString", "coordinates": paths} if paths else None
    if not geom:
        return None
    oid = a.get("OBJECTID") or a.get("fid")
    props = {"id": f"{src.id}-{oid}", "owner": src.owner,
             "kind": "service" if src.kind == "secondary" and a.get("USAGE") == "Service" else src.kind,
             "voltage": kilovolts(a.get("NOMINAL_VOLTAGE")), "feeder": a.get("FEEDER_NAME")}
    return {"type": "Feature", "geometry": geom, "properties": {k: v for k, v in props.items() if v is not None}}


async def query(client, src, box=None, where="1=1"):
    """All features of one layer in a box. Returns (features, complete)."""
    params = {"where": where, "outFields": src.fields, "outSR": 4326, "geometryPrecision": 6,
              "f": "json", "resultRecordCount": PAGE}
    if box:
        params |= {"geometry": ",".join(f"{v:.6f}" for v in box), "geometryType": "esriGeometryEnvelope",
                   "inSR": 4326, "spatialRel": "esriSpatialRelIntersects"}
    out = []
    for page in range(MAX_PAGES):
        r = await client.get(src.url + "/query", params=params | {"resultOffset": page * PAGE}, timeout=25)
        r.raise_for_status()
        data = r.json()
        if "error" in data:
            raise ValueError(data["error"].get("message") or "query failed")
        out += [f for f in (to_feature(src, x) for x in data.get("features", [])) if f]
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
        return {**none, "quality": "underground"}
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
