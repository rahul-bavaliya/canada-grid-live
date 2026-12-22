// Sketch the neighbourhood grid where no real local lines are mapped: one line
// along each back lane (or the street where there is no lane), a drop to every
// building, a tie to substations.
// This is a guess from street and building shapes, never utility data.
const STREETS = new Set(['minor', 'tertiary', 'secondary', 'primary']);
const SERVED_M = 60;        // farthest a building may be from its line
const LANE_M = 45;          // a back lane this close wins over the street in front
const MAPPED_M = 35;        // skip streets that already have a real mapped line
const TIE_M = 300;          // substation to street
const MIN_BUILDING_M2 = 45; // ignore sheds and garages
const MAX_BUILDINGS = 6000;
const CELL = 100;

// Driveways and parking aisles are also 'service' roads, but not lanes.
const isLane = q => q.class === 'service' && (!q.service || q.service === 'alley');

const linesOf = g => g.type === 'LineString' ? [g.coordinates] : g.type === 'MultiLineString' ? g.coordinates : [];
const ringsOf = g => g.type === 'Polygon' ? [g.coordinates[0]] : g.type === 'MultiPolygon' ? g.coordinates.map(p => p[0]) : [];

function foot(p, a, b) {
  const dx = b[0] - a[0], dy = b[1] - a[1], l2 = dx * dx + dy * dy;
  const t = l2 ? Math.max(0, Math.min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / l2)) : 0;
  return [a[0] + t * dx, a[1] + t * dy];
}
const gap = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1]);

class Segments {
  constructor() { this.cells = new Map(); }
  add(a, b, part) {
    const s = { a, b, part }, n = Math.max(1, Math.ceil(gap(a, b) / (CELL / 2)));
    let last;
    for (let i = 0; i <= n; i++) {
      const k = `${Math.floor((a[0] + (b[0] - a[0]) * i / n) / CELL)},${Math.floor((a[1] + (b[1] - a[1]) * i / n) / CELL)}`;
      if (k === last) continue;
      last = k;
      const c = this.cells.get(k); if (c) c.push(s); else this.cells.set(k, [s]);
    }
  }
  near(p, limit) {
    const r = Math.ceil(limit / CELL), cx = Math.floor(p[0] / CELL), cy = Math.floor(p[1] / CELL), out = new Map();
    for (let x = cx - r; x <= cx + r; x++) for (let y = cy - r; y <= cy + r; y++)
      for (const s of this.cells.get(`${x},${y}`) || []) {
        if (out.has(s)) continue;
        const at = foot(p, s.a, s.b), d = gap(p, at);
        if (d <= limit) out.set(s, { s, at, d });
      }
    return [...out.values()].sort((m, n) => m.d - n.d);
  }
}

// Cut lines into the pieces that lie inside any of the outage rings.
export function insideOutages(lines, rings) {
  const boxes = rings.map(r => ({ r, x0: Math.min(...r.map(c => c[0])), x1: Math.max(...r.map(c => c[0])), y0: Math.min(...r.map(c => c[1])), y1: Math.max(...r.map(c => c[1])) }));
  const hit = p => boxes.some(b => {
    if (p[0] < b.x0 || p[0] > b.x1 || p[1] < b.y0 || p[1] > b.y1) return false;
    let odd = false;
    for (let i = 0, j = b.r.length - 1; i < b.r.length; j = i++) {
      const [xi, yi] = b.r[i], [xj, yj] = b.r[j];
      if ((yi > p[1]) !== (yj > p[1]) && p[0] < (xj - xi) * (p[1] - yi) / (yj - yi) + xi) odd = !odd;
    }
    return odd;
  });
  const out = [];
  for (const line of lines) {
    let run = null;
    for (let i = 1; i < line.length; i++) {
      const a = line[i - 1], b = line[i], n = Math.max(1, Math.ceil(Math.hypot(b[0] - a[0], b[1] - a[1]) / 0.00015));
      for (let k = 0; k < n; k++) {
        const at = t => [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t];
        if (!hit(at((k + 0.5) / n))) { run = null; continue; }
        if (!run) out.push(run = [at(k / n)]);
        run.push(at((k + 1) / n));
      }
    }
  }
  return out;
}

// bounds: [west, south, east, north]. drops: draw a line to each building.
export function estimateLocal({ streets, buildings, lines, substations, bounds, drops }) {
  const [w, s, e, n] = bounds, kx = 111320 * Math.cos((s + n) / 2 * Math.PI / 180), ky = 110540;
  const m = c => [(c[0] - w) * kx, (c[1] - s) * ky], ll = p => [w + p[0] / kx, s + p[1] / ky];
  const W = (e - w) * kx, H = (n - s) * ky, pad = 150;
  const touches = (a, b) => Math.max(a[0], b[0]) > -pad && Math.min(a[0], b[0]) < W + pad && Math.max(a[1], b[1]) > -pad && Math.min(a[1], b[1]) < H + pad;

  const real = new Segments();
  for (const f of lines) if (!(Number(f.properties.voltage) >= 60)) for (const c of linesOf(f.geometry)) {
    const p = c.map(m);
    for (let i = 1; i < p.length; i++) if (touches(p[i - 1], p[i])) real.add(p[i - 1], p[i]);
  }

  const index = new Segments(), parts = [], seen = new Set();
  for (const f of streets) {
    const q = f.properties;
    if (!(STREETS.has(q.class) || isLane(q)) || q.ramp || q.brunnel === 'tunnel') continue;
    for (const c of linesOf(f.geometry)) {
      const key = `${c[0]}|${c.at(-1)}|${c.length}`;
      if (seen.has(key)) continue;
      seen.add(key);
      const p = c.map(m), part = { runs: [], used: false, lane: isLane(q) };
      let run = null;
      for (let i = 1; i < p.length; i++) {
        const a = p[i - 1], b = p[i], mid = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
        if (!touches(a, b) || real.near(mid, MAPPED_M).length) { run = null; continue; }
        if (!run) part.runs.push(run = [c[i - 1]]);
        run.push(c[i]);
        index.add(a, b, part);
      }
      if (part.runs.length) parts.push(part);
    }
  }

  const out = [], done = new Set();
  const push = (kind, coordinates) => out.push({ type: 'Feature', properties: { kind }, geometry: { type: 'LineString', coordinates } });
  let count = 0;
  for (const f of buildings) for (const ring of ringsOf(f.geometry)) {
    if (count >= MAX_BUILDINGS) break;
    const p = ring.map(m);
    let area = 0, x = 0, y = 0;
    for (let i = 1; i < p.length; i++) { area += p[i - 1][0] * p[i][1] - p[i][0] * p[i - 1][1]; x += p[i][0]; y += p[i][1]; }
    if (Math.abs(area) / 2 < MIN_BUILDING_M2) continue;
    const at = [x / (p.length - 1), y / (p.length - 1)];
    if (!touches(at, at)) continue;
    const key = `${Math.round(at[0] / 3)},${Math.round(at[1] / 3)}`;   // same building seen in two tiles
    if (done.has(key)) continue;
    done.add(key); count++;
    const st = index.near(at, SERVED_M), known = real.near(at, SERVED_M)[0];
    // A real mapped line wins, then a back lane, then the nearest street.
    const best = known || st.find(h => h.s.part.lane && h.d <= LANE_M) || st[0];
    if (best && !known) best.s.part.used = true;
    if (drops && best) push('drop', [ll(at), ll(best.at)]);
  }
  for (const f of substations) {
    if (f.geometry.type !== 'Point') continue;
    const at = m(f.geometry.coordinates);
    if (!touches(at, at)) continue;
    const h = index.near(at, TIE_M).find(k => k.s.part.used);
    if (h) push('local', [f.geometry.coordinates, ll(h.at)]);
  }
  for (const part of parts) if (part.used) for (const r of part.runs) push('local', r);
  return out;
}
