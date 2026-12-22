"""Estimate the route from a house to its substation over lines mapped in
OpenStreetMap. Utilities do not publish the real house-to-feeder link, so the
result is a best guess and is always labelled as an estimate."""
import heapq
import math
from collections import defaultdict

RADIUS_M = 15000
MAX_DROP_M = 1500        # farthest a house may sit from the line we attach it to
TRANSMISSION_V = 60000   # houses never connect directly to lines at or above this
SUBSTATION_REACH_M = 100


def overpass_query(lat, lon, r=RADIUS_M):
    around = f"(around:{r},{lat:.6f},{lon:.6f})"
    return (f'[out:json][timeout:40];(way["power"~"^(line|minor_line|cable|minor_cable)$"]{around};'
            f'nwr["power"="substation"]{around};);out geom;')


def volts(tags):
    vals = [int(v) for v in tags.get("voltage", "").split(";") if v.strip().isdigit()]
    return max(vals) if vals else None


def trace(lat, lon, elements):
    kx, ky = 111320 * math.cos(math.radians(lat)), 110540
    xy = lambda p: ((p["lon"] - lon) * kx, (p["lat"] - lat) * ky)
    ll = lambda p: [lon + p[0] / kx, lat + p[1] / ky]

    subs, lines = [], []
    for e in elements:
        tags = e.get("tags", {})
        if tags.get("power") == "substation":
            if e["type"] == "node":
                box = (*xy(e), *xy(e))
            elif "bounds" in e:
                b = e["bounds"]
                box = (*xy({"lon": b["minlon"], "lat": b["minlat"]}), *xy({"lon": b["maxlon"], "lat": b["maxlat"]}))
            else:
                continue
            subs.append((box, e))
        elif e["type"] == "way" and e.get("geometry"):
            lines.append(e)

    local = [w for w in lines if (volts(w.get("tags", {})) or 0) < TRANSMISSION_V]

    best = None                                     # nearest point on a local line
    pos, graph = {}, defaultdict(list)
    for w in local:
        pts = [xy(p) for p in w["geometry"]]
        for i, (n, p) in enumerate(zip(w["nodes"], pts)):
            pos[n] = p
            if i:
                m, q = w["nodes"][i - 1], pts[i - 1]
                d = math.dist(p, q)
                graph[m].append((n, d))
                graph[n].append((m, d))
                t = 0 if d == 0 else max(0, min(1, -(q[0] * (p[0] - q[0]) + q[1] * (p[1] - q[1])) / d ** 2))
                foot = (q[0] + t * (p[0] - q[0]), q[1] + t * (p[1] - q[1]))
                gap = math.hypot(*foot)
                if best is None or gap < best[0]:
                    best = (gap, foot, m, n, w)

    def box_gap(p, b):
        return math.hypot(max(b[0] - p[0], 0, p[0] - b[2]), max(b[1] - p[1], 0, p[1] - b[3]))

    def sub_info(s):
        b, e = s
        t = e.get("tags", {})
        return {"name": t.get("name"), "operator": t.get("operator"), "voltage": t.get("voltage"),
                "coordinates": ll(((b[0] + b[2]) / 2, (b[1] + b[3]) / 2))}

    house = [lon, lat]
    nearest = min(subs, key=lambda s: box_gap((0, 0), s[0]), default=None)

    if best and best[0] <= MAX_DROP_M:
        gap, foot, a, b, way = best
        dist = {a: math.dist(foot, pos[a]), b: math.dist(foot, pos[b])}
        prev, heap, done = {}, [(d, n) for n, d in dist.items()], set()
        heapq.heapify(heap)
        goal = None
        while heap:
            d, n = heapq.heappop(heap)
            if n in done:
                continue
            done.add(n)
            hit = next((s for s in subs if box_gap(pos[n], s[0]) <= SUBSTATION_REACH_M), None)
            if hit:
                goal = (n, hit, d)
                break
            for m, w in graph[n]:
                if d + w < dist.get(m, math.inf):
                    dist[m], prev[m] = d + w, n
                    heapq.heappush(heap, (d + w, m))
        t = way.get("tags", {})
        res = {"drop": [house, ll(foot)], "drop_m": round(gap),
               "line": {"name": t.get("name"), "operator": t.get("operator"), "voltage": t.get("voltage"),
                        "osm": f"https://www.openstreetmap.org/way/{way['id']}"}}
        if goal:
            n, sub, d = goal
            path = [n]
            while path[-1] in prev:
                path.append(prev[path[-1]])
            s = sub_info(sub)
            return {**res, "quality": "traced", "route_m": round(d), "substation": s,
                    "route": [ll(foot)] + [ll(pos[x]) for x in reversed(path)] + [s["coordinates"]]}
        return {**res, "quality": "line_only", "route": None, "route_m": None,
                "substation": sub_info(nearest) if nearest else None}
    return {"quality": "unmapped", "drop": None, "drop_m": None, "line": None, "route": None, "route_m": None,
            "substation": sub_info(nearest) if nearest else None}
