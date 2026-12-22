"""Read power lines and substations from OpenInfraMap vector tiles and turn them
into the element shape trace.py expects. Same data as the lines on the map."""
import asyncio
import math
import struct
from collections import defaultdict

TILE_URL = "https://openinframap.org/tiles/{z}/{x}/{y}.pbf"
ZOOM = 12            # lowest zoom with every line and substation; 3x3 tiles reach 6+ km
JOIN_UNITS = 5       # join line ends this close together (about 5-8 m in Canada)


# ------------------------------------------------- minimal vector tile reader
def _varint(b, i):
    r = s = 0
    while True:
        c = b[i]
        i += 1
        r |= (c & 127) << s
        if c < 128:
            return r, i
        s += 7


def _fields(b):
    i = 0
    while i < len(b):
        k, i = _varint(b, i)
        wire = k & 7
        if wire == 0:
            v, i = _varint(b, i)
        elif wire == 2:
            n, i = _varint(b, i)
            v, i = b[i:i + n], i + n
        else:
            n = 8 if wire == 1 else 4
            v, i = b[i:i + n], i + n
        yield k >> 3, v


def _packed(b):
    out, i = [], 0
    while i < len(b):
        v, i = _varint(b, i)
        out.append(v)
    return out


def _zig(v):
    return (v >> 1) ^ -(v & 1)


def _value(b):
    for f, v in _fields(b):
        if f == 1:
            return v.decode()
        if f == 2:
            return struct.unpack("<f", v)[0]
        if f == 3:
            return struct.unpack("<d", v)[0]
        if f == 4:
            return v - (1 << 64) if v >> 63 else v
        if f == 5:
            return v
        if f == 6:
            return _zig(v)
        if f == 7:
            return bool(v)


def _geometry(cmds):
    parts, x, y, i = [], 0, 0, 0
    while i < len(cmds):
        op, n = cmds[i] & 7, cmds[i] >> 3
        i += 1
        if op == 7:
            continue
        for _ in range(n):
            x, y = x + _zig(cmds[i]), y + _zig(cmds[i + 1])
            i += 2
            if op == 1:
                parts.append([])
            parts[-1].append((x, y))
    return parts


def read_tile(data, wanted):
    """{layer: [(id, properties, parts)]} plus the tile extent."""
    out, extent = defaultdict(list), 4096
    for f, layer in _fields(data):
        if f != 3:
            continue
        name, keys, vals, feats = "", [], [], []
        ext = 4096
        for g, v in _fields(layer):
            if g == 1:
                name = v.decode()
            elif g == 2:
                feats.append(v)
            elif g == 3:
                keys.append(v.decode())
            elif g == 4:
                vals.append(_value(v))
            elif g == 5:
                ext = v
        if name not in wanted:
            continue
        extent = ext
        for raw in feats:
            fid, tags, geom = None, [], []
            for g, v in _fields(raw):
                if g == 1:
                    fid = v
                elif g == 2:
                    tags = _packed(v)
                elif g == 4:
                    geom = _packed(v)
            props = {keys[tags[i]]: vals[tags[i + 1]] for i in range(0, len(tags), 2)}
            out[name].append((fid, props, _geometry(geom)))
    return out, extent


# ----------------------------------------------------------- tiles -> elements
def tile_xy(lat, lon, z=ZOOM):
    n = 2 ** z
    return int((lon + 180) / 360 * n), int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n)


def _lonlat(p, extent, z=ZOOM):
    n = 2 ** z * extent
    return {"lon": p[0] / n * 360 - 180, "lat": math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * p[1] / n))))}


def _volts(props):
    kvs = [props.get(k) for k in ("voltage", "voltage_2", "voltage_3", "voltage_4")]
    return ";".join(str(round(float(v) * 1000)) for v in kvs if v) or None


def _tags(props, power):
    t = {"power": power, "name": props.get("name"), "operator": props.get("operator"),
         "voltage": _volts(props), "substation": props.get("substation")}
    return {k: v for k, v in t.items() if v}


def to_elements(tiles):
    """tiles: [(x, y, bytes)]. Vertices sit on one world-wide integer grid, so a
    vertex shared by two lines or two tiles becomes the same node."""
    subs, ways, extent = {}, [], 4096
    for tx, ty, data in tiles:
        layers, extent = read_tile(data, {"power_line", "power_substation_point"})
        ox, oy = tx * extent, ty * extent
        for fid, p, parts in layers["power_substation_point"]:
            if parts and not p.get("disused") and not p.get("construction"):
                x, y = parts[0][0]
                pt = (x + ox, y + oy)
                subs[fid or pt] = {"type": "node", "id": fid, "tags": _tags(p, "substation"), **_lonlat(pt, extent)}
        for fid, p, parts in layers["power_line"]:
            if p.get("disused") or p.get("construction"):
                continue
            for part in parts:
                pts = [(x + ox, y + oy) for x, y in part]
                if len(pts) > 1:
                    ways.append([fid, _tags(p, p.get("type") or "line"), pts])

    # Line ends that stop on, or just short of, another line get joined to it.
    # This also reconnects lines that were cut at a tile edge.
    segs = [(a, b) for _, _, pts in ways for a, b in zip(pts, pts[1:])]
    uses = defaultdict(int)
    for a, b in segs:
        uses[a] += 1
        uses[b] += 1
    grid, cell = defaultdict(list), 256
    for s in segs:
        (ax, ay), (bx, by) = s
        for gx in range((min(ax, bx) - JOIN_UNITS) // cell, (max(ax, bx) + JOIN_UNITS) // cell + 1):
            for gy in range((min(ay, by) - JOIN_UNITS) // cell, (max(ay, by) + JOIN_UNITS) // cell + 1):
                grid[gx, gy].append(s)
    joins = []
    for end in {p for _, _, pts in ways for p in (pts[0], pts[-1]) if uses[p] == 1}:
        for a, b in grid[end[0] // cell, end[1] // cell]:
            if end in (a, b):
                continue
            dx, dy = b[0] - a[0], b[1] - a[1]
            l2 = dx * dx + dy * dy
            t = max(0, min(1, ((end[0] - a[0]) * dx + (end[1] - a[1]) * dy) / l2)) if l2 else 0
            if math.hypot(end[0] - a[0] - t * dx, end[1] - a[1] - t * dy) <= JOIN_UNITS:
                joins += [[None, {"power": "join"}, [end, a]], [None, {"power": "join"}, [end, b]]]
    return list(subs.values()) + [
        {"type": "way", "id": i, "tags": t, "nodes": pts, "geometry": [_lonlat(p, extent) for p in pts]}
        for i, t, pts in ways + joins]


async def fetch_elements(client, lat, lon):
    cx, cy = tile_xy(lat, lon)

    async def one(x, y):
        r = await client.get(TILE_URL.format(z=ZOOM, x=x, y=y))
        if r.status_code in (204, 404):
            return x, y, b""
        r.raise_for_status()
        return x, y, r.content

    return to_elements(await asyncio.gather(*(one(cx + i, cy + j) for i in (-1, 0, 1) for j in (-1, 0, 1))))
