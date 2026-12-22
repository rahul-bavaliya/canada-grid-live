// Works out which outages are new since the last refresh. No page code here, so it can be tested.
const OLD_MS = 3 * 3600e3;          // a "new" record that started long ago is a renumbered one
const KEEP = 20000;

export function middle(g) {
  if (!g) return null;
  const flat = [];
  (function walk(c) { typeof c[0] === 'number' ? flat.push(c) : c.forEach(walk); })(g.coordinates);
  const xs = flat.map(c => c[0]), ys = flat.map(c => c[1]), mid = a => (a.reduce((m, v) => Math.min(m, v), Infinity) + a.reduce((m, v) => Math.max(m, v), -Infinity)) / 2;
  return [mid(xs), mid(ys)];
}

// Utilities renumber outages, so remember the place and start time as well as the id.
function keys(o) {
  const c = middle(o.geometry), p = o.properties;
  return c && p.start ? [p.id, `${p.feed}|${c[0].toFixed(3)},${c[1].toFixed(3)}|${p.start}`] : [p.id];
}

export const makeState = () => ({ seen: new Set(), feeds: new Set() });

/** New outages in this snapshot. The first good answer from a utility only sets its starting point. */
export function findNew(state, features, feeds, now = Date.now()) {
  const working = new Set(feeds.filter(f => f.ok).map(f => f.id)), found = [];
  for (const o of features) {
    const p = o.properties, ks = keys(o), known = ks.some(k => state.seen.has(k));
    ks.forEach(k => state.seen.add(k));
    if (p.status === 'Group of nearby outages') continue;   // groups move as outages join and leave
    if (known || !state.feeds.has(p.feed) || !working.has(p.feed)) continue;
    if (p.start && now - Date.parse(p.start) > OLD_MS) continue;
    found.push(o);
  }
  working.forEach(id => state.feeds.add(id));
  if (state.seen.size > KEEP) state.seen = new Set([...state.seen].slice(-KEEP / 2));
  return found;
}

/** Is an outage inside [west, south, east, north]? No box means everywhere. */
export function inBox(o, box) {
  if (!box) return true;
  const c = middle(o.geometry);
  return !!c && c[0] >= box[0] && c[0] <= box[2] && c[1] >= box[1] && c[1] <= box[3];
}

export function span(ms) {
  const m = Math.max(0, Math.round(ms / 60000)), d = Math.floor(m / 1440), h = Math.floor(m % 1440 / 60);
  return d ? `${d} d ${h} h` : h ? `${h} h ${m % 60} min` : `${m} min`;
}
