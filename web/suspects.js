// Which mapped lines sit inside an outage? Utilities publish the affected area,
// not the faulted line, so this returns candidates, never a confirmed fault.
const POINT_RADIUS_M = 400;   // search distance when only a marker is published
const EDGE_M = 30;            // tolerance around a published outage polygon
const TRANSMISSION_KV = 60;
const BIG_OUTAGE = 5000;      // customers; above this a transmission fault is plausible

const linesOf = g => g.type === 'LineString' ? [g.coordinates] : g.type === 'MultiLineString' ? g.coordinates : [];
const ringsOf = g => g.type === 'Polygon' ? [g.coordinates[0]] : g.type === 'MultiPolygon' ? g.coordinates.map(p => p[0]) : [];

function segDist(p, a, b) {
  const dx = b[0] - a[0], dy = b[1] - a[1], l2 = dx * dx + dy * dy;
  const t = l2 ? Math.max(0, Math.min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / l2)) : 0;
  return Math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy);
}
const side = (a, b, c) => (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]);
const crosses = (a, b, c, d) => side(a, b, c) * side(a, b, d) < 0 && side(c, d, a) * side(c, d, b) < 0;
function inside(p, ring) {
  let hit = false;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const [xi, yi] = ring[i], [xj, yj] = ring[j];
    if ((yi > p[1]) !== (yj > p[1]) && p[0] < (xj - xi) * (p[1] - yi) / (yj - yi) + xi) hit = !hit;
  }
  return hit;
}
function segToRing(a, b, ring) {
  if (inside(a, ring) || inside(b, ring)) return 0;
  let best = Infinity;
  for (let i = 1; i < ring.length; i++) {
    const c = ring[i - 1], d = ring[i];
    if (crosses(a, b, c, d)) return 0;
    best = Math.min(best, segDist(a, c, d), segDist(b, c, d), segDist(c, a, b), segDist(d, a, b));
  }
  return best;
}

export const isTransmission = p => Number(p.voltage) >= TRANSMISSION_KV;

export function findSuspects(outage, lines) {
  const { precision, customers } = outage.properties, g = outage.geometry;
  if (!g || precision === 'region') return [];
  const rings0 = ringsOf(g), isArea = rings0.length > 0;
  const o = isArea ? rings0[0][0] : g.coordinates;
  const kx = 111320 * Math.cos(o[1] * Math.PI / 180), ky = 110540;
  const m = c => [(c[0] - o[0]) * kx, (c[1] - o[1]) * ky];
  const rings = rings0.map(r => r.map(m)), limit = isArea ? EDGE_M : POINT_RADIUS_M;
  const pts = isArea ? rings.flat() : [[0, 0]];
  const box = [0, 1].flatMap(k => { const v = pts.map(p => p[k]); return [Math.min(...v) - limit, Math.max(...v) + limit]; });

  const found = new Map();
  for (const f of lines) {
    const p = f.properties;
    const key = f.id ?? `${p.name}|${p.voltage}|${p.type}|${JSON.stringify(linesOf(f.geometry)[0]?.[0])}`;
    for (const line of linesOf(f.geometry)) {
      let run = null;
      for (let i = 1; i < line.length; i++) {
        const a = m(line[i - 1]), b = m(line[i]);
        const near = Math.max(a[0], b[0]) >= box[0] && Math.min(a[0], b[0]) <= box[1]
                  && Math.max(a[1], b[1]) >= box[2] && Math.min(a[1], b[1]) <= box[3];
        const d = !near ? Infinity : isArea ? Math.min(...rings.map(r => segToRing(a, b, r))) : segDist([0, 0], a, b);
        if (d > limit) { run = null; continue; }
        let s = found.get(key);
        if (!s) found.set(key, s = { key, properties: p, distance: Infinity, parts: [] });
        s.distance = Math.min(s.distance, d);
        if (!run) s.parts.push(run = [line[i - 1]]);
        run.push(line[i]);
      }
    }
  }
  const all = [...found.values()].map(s => ({
    ...s, grade: !isTransmission(s.properties) || customers >= BIG_OUTAGE ? 'likely' : 'possible',
  }));
  all.sort((a, b) => (a.grade === b.grade ? 0 : a.grade === 'likely' ? -1 : 1) || a.distance - b.distance);
  return isArea ? all : all.slice(0, 3);
}
