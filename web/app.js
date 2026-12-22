import { findSuspects } from './suspects.js';

const $ = id => document.getElementById(id);
const CANADA = [[-141, 41.5], [-52, 70]];
const EMPTY = { type: 'FeatureCollection', features: [] };
const LINE_ZOOM = 9;                 // local lines only exist in tiles from about here
const calm = matchMedia('(prefers-reduced-motion: reduce)').matches;
const fc = features => ({ type: 'FeatureCollection', features });
const el = (tag, props = {}, ...kids) => { const n = Object.assign(document.createElement(tag), props); n.append(...kids); return n; };

/* ---------- map style ---------- */
const kv = ['coalesce', ['to-number', ['get', 'voltage']], 0];
const vis = on => ({ visibility: on ? 'visible' : 'none' });
const DARK = ['dark-water', 'dark-road'];
const font = ['Noto Sans Regular'];

const homePad = () => innerWidth > 760 ? { left: 370, right: 20, top: 60, bottom: 20 } : { left: 10, right: 10, top: 60, bottom: innerHeight * 0.52 };

const map = new maplibregl.Map({
  container: 'map', hash: true, maxPitch: 80, bounds: CANADA, fitBoundsOptions: { padding: homePad() }, attributionControl: false,
  style: {
    version: 8,
    projection: { type: 'globe' },
    sky: { 'atmosphere-blend': ['interpolate', ['linear'], ['zoom'], 0, 1, 6, 0] },
    glyphs: 'https://tiles.openfreemap.org/fonts/{fontstack}/{range}.pbf',
    sources: {
      satellite: { type: 'raster', tileSize: 256, maxzoom: 18, attribution: 'Imagery © Esri, Maxar, Earthstar Geographics',
        tiles: ['https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}'] },
      base: { type: 'vector', url: 'https://tiles.openfreemap.org/planet' },
      power: { type: 'vector', maxzoom: 17, tiles: ['https://openinframap.org/tiles/{z}/{x}/{y}.pbf'],
        attribution: 'Grid © <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> via <a href="https://openinframap.org">OpenInfraMap</a>' },
      terrain: { type: 'raster-dem', encoding: 'terrarium', tileSize: 256, maxzoom: 14,
        tiles: ['https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png'], attribution: 'Terrain: Mapzen / AWS' },
      towers: { type: 'geojson', data: EMPTY }, outages: { type: 'geojson', data: EMPTY },
      marks: { type: 'geojson', data: EMPTY }, suspects: { type: 'geojson', data: EMPTY },
      trace: { type: 'geojson', data: EMPTY },
    },
    layers: [
      { id: 'bg', type: 'background', paint: { 'background-color': '#142027' } },
      { id: 'satellite', type: 'raster', source: 'satellite', paint: { 'raster-saturation': -0.35, 'raster-brightness-max': 0.72 } },
      { id: 'dark-water', type: 'fill', source: 'base', 'source-layer': 'water', layout: vis(false), paint: { 'fill-color': '#0a1318' } },
      { id: 'dark-road', type: 'line', source: 'base', 'source-layer': 'transportation', minzoom: 8, layout: vis(false),
        paint: { 'line-color': '#33454e', 'line-width': ['interpolate', ['linear'], ['zoom'], 8, 0.4, 16, 4] } },
      { id: 'border', type: 'line', source: 'base', 'source-layer': 'boundary', filter: ['<=', ['get', 'admin_level'], 4],
        paint: { 'line-color': '#c5d3d8', 'line-opacity': 0.45, 'line-width': 0.8 } },
      { id: 'outage-area', type: 'fill', source: 'outages', filter: ['!=', ['geometry-type'], 'Point'],
        paint: { 'fill-color': '#ff4a32', 'fill-opacity': 0.24 } },
      { id: 'outage-edge', type: 'line', source: 'outages', filter: ['!=', ['geometry-type'], 'Point'],
        paint: { 'line-color': '#ff4a32', 'line-width': 1.2, 'line-dasharray': [3, 2] } },
      { id: 'line-case', type: 'line', source: 'power', 'source-layer': 'power_line', layout: { 'line-join': 'round' },
        paint: { 'line-color': '#04121a', 'line-opacity': 0.7,
          'line-width': ['interpolate', ['linear'], ['zoom'], 3, 1.6, 8, 3.2, 14, 5.5] } },
      { id: 'line', type: 'line', source: 'power', 'source-layer': 'power_line',
        layout: { 'line-join': 'round', 'line-sort-key': kv },
        paint: { 'line-color': ['step', kv, '#45b4e8', 100, '#9fe0ff', 315, '#f4fbff'],
          'line-width': ['interpolate', ['linear'], ['zoom'],
            3, ['step', kv, 0.4, 100, 0.7, 315, 1.3], 8, ['step', kv, 1, 100, 1.6, 315, 2.6], 14, ['step', kv, 2, 100, 3, 315, 4.2]] } },
      { id: 'suspect-glow', type: 'line', source: 'suspects', paint: { 'line-color': '#ff4a32', 'line-width': 14, 'line-blur': 10,
          'line-opacity': ['match', ['get', 'grade'], 'likely', 0.6, 0.15] } },
      { id: 'suspect', type: 'line', source: 'suspects', layout: { 'line-cap': 'round' },
        paint: { 'line-color': ['match', ['get', 'grade'], 'likely', '#ff4a32', '#ffb03a'], 'line-width': ['match', ['get', 'grade'], 'likely', 5, 3] } },
      { id: 'trace-route', type: 'line', source: 'trace', filter: ['==', ['get', 'kind'], 'route'], layout: { 'line-cap': 'round', 'line-join': 'round' },
        paint: { 'line-color': '#d2f25a', 'line-width': 5 } },
      { id: 'trace-guess-case', type: 'line', source: 'trace', filter: ['==', ['get', 'kind'], 'guess'], paint: { 'line-color': '#0f1c22', 'line-width': 8, 'line-opacity': 0.75 } },
      { id: 'trace-guess', type: 'line', source: 'trace', filter: ['==', ['get', 'kind'], 'guess'],
        paint: { 'line-color': '#d2f25a', 'line-width': 4, 'line-dasharray': [2, 1.2] } },
      { id: 'trace-drop', type: 'line', source: 'trace', filter: ['==', ['get', 'kind'], 'drop'],
        paint: { 'line-color': '#d2f25a', 'line-width': 3, 'line-dasharray': [1.5, 1.2] } },
      { id: 'buildings', type: 'fill-extrusion', source: 'base', 'source-layer': 'building', minzoom: 14,
        paint: { 'fill-extrusion-color': '#c3ced2', 'fill-extrusion-opacity': 0.8,
          'fill-extrusion-height': ['coalesce', ['get', 'render_height'], 5], 'fill-extrusion-base': ['coalesce', ['get', 'render_min_height'], 0] } },
      { id: 'substation', type: 'fill-extrusion', source: 'power', 'source-layer': 'power_substation', minzoom: 13,
        paint: { 'fill-extrusion-color': '#9fe0ff', 'fill-extrusion-height': 6, 'fill-extrusion-opacity': 0.75 } },
      { id: 'towers', type: 'fill-extrusion', source: 'towers', minzoom: 13,
        paint: { 'fill-extrusion-color': '#f4fbff', 'fill-extrusion-height': ['get', 'h'] } },
      { id: 'substation-dot', type: 'circle', source: 'power', 'source-layer': 'power_substation_point', minzoom: 7,
        paint: { 'circle-radius': ['interpolate', ['linear'], ['zoom'], 7, 1.8, 13, 5], 'circle-color': '#0f1c22', 'circle-stroke-color': '#9fe0ff', 'circle-stroke-width': 1.6 } },
      { id: 'place', type: 'symbol', source: 'base', 'source-layer': 'place', filter: ['in', ['get', 'class'], ['literal', ['city', 'town', 'village']]],
        layout: { 'text-field': ['coalesce', ['get', 'name:en'], ['get', 'name']], 'text-font': font, 'text-size': ['match', ['get', 'class'], 'city', 14, 12],
          'symbol-sort-key': ['coalesce', ['get', 'rank'], 99] },
        paint: { 'text-color': '#ffffff', 'text-halo-color': '#0f1c22', 'text-halo-width': 1.4 } },
      { id: 'mark', type: 'circle', source: 'marks',
        paint: { 'circle-color': ['case', ['get', 'planned'], '#ffb03a', '#ff4a32'], 'circle-opacity': ['match', ['get', 'precision'], 'region', 0.25, 0.85],
          'circle-stroke-color': ['match', ['get', 'precision'], 'region', '#ffb03a', '#ffffff'], 'circle-stroke-width': 1.3,
          'circle-radius': ['match', ['get', 'precision'], 'region', 14,
            ['interpolate', ['linear'], ['sqrt', ['coalesce', ['get', 'customers'], 1]], 1, 4, 30, 10, 120, 24]] } },
      { id: 'trace-end', type: 'circle', source: 'trace', filter: ['==', ['geometry-type'], 'Point'],
        paint: { 'circle-radius': 7, 'circle-color': '#d2f25a', 'circle-stroke-color': '#0f1c22', 'circle-stroke-width': 2 } },
    ],
  },
});
map.addControl(new maplibregl.NavigationControl({ visualizePitch: true }), 'top-right');
map.addControl(new maplibregl.AttributionControl({ compact: true }), 'bottom-right');

/* ---------- helpers ---------- */
let toastTimer;
function toast(text) { $('toast').textContent = text; $('toast').hidden = false; clearTimeout(toastTimer); toastTimer = setTimeout(() => $('toast').hidden = true, 6000); }
async function api(path) {
  const r = await fetch(path);
  if (!r.ok) { const e = await r.json().catch(() => ({})); throw new Error(typeof e.detail === 'string' ? e.detail : 'That request did not work.'); }
  return r.json();
}
const fly = (center, zoom, pitch = 55) => map.flyTo({ center, zoom, pitch, duration: calm ? 0 : 2600 });
const when = iso => iso ? new Date(iso).toLocaleString('en-CA', { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit', timeZoneName: 'short' }) : null;
const num = n => n.toLocaleString('en-CA');
const people = p => p.customers_text ? `${p.customers_text} customers` : p.customers == null ? 'Customer count not published' : `${num(p.customers)} customer${p.customers === 1 ? '' : 's'}`;
const lineName = p => [p.name || ({ cable: 'Underground cable', minor_cable: 'Underground cable', minor_line: 'Distribution line' }[p.type] ?? 'Unnamed line'),
  p.voltage ? `${p.voltage} kV` : 'voltage not mapped'].join(', ');
function anchor(g) {
  if (!g) return null;
  if (g.type === 'Point') return g.coordinates;
  const ring = g.type === 'Polygon' ? g.coordinates[0] : g.coordinates[0][0];
  const xs = ring.map(c => c[0]), ys = ring.map(c => c[1]);
  return [(Math.min(...xs) + Math.max(...xs)) / 2, (Math.min(...ys) + Math.max(...ys)) / 2];
}
function facts(rows) { const dl = el('dl'); for (const [k, v] of rows) if (v) dl.append(el('dt', { textContent: k }), el('dd', {}, v)); return dl; }
function showDetail(...kids) {
  const close = el('button', { className: 'close', textContent: 'Close', onclick: () => { selected = null; $('detail').hidden = true; map.getSource('trace').setData(EMPTY); } });
  $('detail').replaceChildren(close, ...kids); $('detail').hidden = false; openPanel(true); $('body').scrollTop = 0;
}

/* ---------- outages ---------- */
let outages = [], feeds = {}, selected = null;

async function loadOutages() {
  let data;
  try { data = await api('/api/outages'); } catch { $('count').textContent = 'Could not reach the outage service. Retrying in a minute.'; return; }
  outages = data.features; feeds = Object.fromEntries(data.feeds.map(f => [f.id, f]));
  map.getSource('outages').setData(fc(outages.filter(o => o.geometry)));
  map.getSource('marks').setData(fc(outages.filter(o => o.geometry).map(o => ({ type: 'Feature', geometry: { type: 'Point', coordinates: anchor(o.geometry) }, properties: o.properties }))));

  const up = data.feeds.filter(f => f.ok).length;
  $('total').textContent = num(outages.reduce((s, o) => s + (o.properties.customers || 0), 0));
  $('count').textContent = `${num(outages.length)} outages from ${up} of ${data.feeds.length} connected utilities. Checked ${new Date(data.checked * 1000).toLocaleTimeString('en-CA', { hour: 'numeric', minute: '2-digit', hour12: false })}.`;
  $('feeds').replaceChildren(...data.feeds.map(f => el('li', {}, el('span', { textContent: f.name }),
    el('span', { className: f.ok ? 'quiet' : 'bad', textContent: f.ok ? `${f.count} outage${f.count === 1 ? '' : 's'}` : f.count ? `${f.count}, not updating` : 'No connection' }))));
  const top = [...outages].sort((a, b) => (b.properties.customers || 0) - (a.properties.customers || 0)).slice(0, 25);
  $('list').replaceChildren(...top.map(o => {
    const p = o.properties;
    return el('li', {}, el('button', { onclick: () => pick(o, true) }, el('b', { textContent: p.customers == null ? '–' : num(p.customers) }),
      el('span', {}, p.area || feeds[p.feed].province, el('small', { textContent: [feeds[p.feed].name, p.cause].filter(Boolean).join(', ') }))));
  }));
  if (selected) { selected = outages.find(o => o.properties.id === selected.properties.id) || null; if (!selected) { $('detail').hidden = true; toast('That outage is no longer listed.'); } }
  refreshLocal();
}

function pick(o, move) {
  selected = o; map.getSource('trace').setData(EMPTY); renderOutage(null);
  if (move && o.geometry) fly(anchor(o.geometry), o.properties.precision === 'region' ? 8 : 14);
  else refreshLocal();
}

function renderOutage(sus) {
  const p = selected.properties, f = feeds[p.feed];
  let note, items = [];
  if (p.precision === 'region') note = `${f.name} publishes only a general location for this one, so the line cannot be narrowed down.`;
  else if (!sus) note = 'Checking the lines in this area…';
  else if (map.getZoom() < LINE_ZOOM) note = 'Zoom in to see which lines are inside this outage.';
  else if (!sus.length) note = 'No mapped power line falls inside this outage. Local lines here may not be in OpenStreetMap yet.';
  else {
    note = `${f.name} publishes the affected location, not the faulted line. These mapped lines are inside it:`;
    items = sus.slice(0, 6).map(s => { const li = el('li', { textContent: lineName(s.properties) + (s.grade === 'likely' ? '' : ' (passing through)') });
      li.style.setProperty('--c', s.grade === 'likely' ? '#ff4a32' : '#ffb03a'); return li; });
    if (sus.length > 6) items.push(el('li', { className: 'quiet', textContent: `and ${sus.length - 6} more` }));
  }
  showDetail(el('h2', { textContent: p.area || `${f.province} outage` }), el('p', { textContent: people(p) + (p.planned ? ', planned work' : '') }),
    facts([['Utility', f.name], ['Cause', p.cause], ['Status', p.status], ['Off since', when(p.start)], ['Expected back', when(p.etr)]]),
    el('h2', { textContent: 'Suspected lines' }), el('p', { className: 'quiet', textContent: note }), el('ul', {}, ...items));
}

/* ---------- things computed from the tiles in view ---------- */
let lastKey = '';
function refreshLocal() {
  if (!map.getSource('suspects')) return;
  const z = map.getZoom(), marks = [], near = z >= LINE_ZOOM;
  if (near) {
    const lines = map.querySourceFeatures('power', { sourceLayer: 'power_line' });
    const b = map.getBounds();
    for (const o of outages) {
      if (!o.geometry || (!b.contains(anchor(o.geometry)) && o !== selected)) continue;
      const sus = findSuspects(o, lines);
      for (const s of sus) marks.push({ type: 'Feature', geometry: { type: 'MultiLineString', coordinates: s.parts }, properties: { grade: s.grade } });
      if (o === selected) renderOutage(sus.length || map.isSourceLoaded('power') ? sus : null);
    }
  } else if (selected) renderOutage([]);

  const seen = new Set(), towers = [];
  if (z >= 13) for (const t of map.querySourceFeatures('power', { sourceLayer: 'power_tower' })) {
    const [x, y] = t.geometry.coordinates, k = `${x.toFixed(5)},${y.toFixed(5)}`;
    if (seen.has(k) || towers.length > 4000) continue;
    seen.add(k);
    const big = t.properties.type !== 'pole', r = big ? 2 : 0.4, dx = r / (111320 * Math.cos(y * Math.PI / 180)), dy = r / 110540;
    towers.push({ type: 'Feature', properties: { h: big ? 32 : 11 },
      geometry: { type: 'Polygon', coordinates: [[[x - dx, y - dy], [x + dx, y - dy], [x + dx, y + dy], [x - dx, y + dy], [x - dx, y - dy]]] } });
  }
  // Only push changed data: setData triggers another idle event.
  const key = JSON.stringify([marks, towers.length, towers[0]?.geometry]);
  if (key === lastKey) return;
  lastKey = key;
  map.getSource('suspects').setData(fc(marks)); map.getSource('towers').setData(fc(towers));
}

/* ---------- house trace ---------- */
let tracing = false;
function setTracing(on) { tracing = on; $('trace').setAttribute('aria-pressed', on); $('tracehint').hidden = !on; map.getCanvas().style.cursor = on ? 'crosshair' : ''; }
$('trace').onclick = () => { setTracing(!tracing); if (tracing && map.getZoom() < 13) toast('Zoom in or search an address, then click the house.'); };

async function traceHouse(lng, lat) {
  selected = null; setTracing(false); map.jumpTo({ center: [lng, lat], zoom: Math.max(map.getZoom(), 15) });
  showDetail(el('h2', { textContent: 'House trace' }), el('p', { textContent: 'Finding the nearest lines. This takes a few seconds.' }));
  let t;
  try { t = await api(`/api/trace?lat=${lat.toFixed(6)}&lon=${lng.toFixed(6)}`); }
  catch (e) { showDetail(el('h2', { textContent: 'House trace' }), el('p', { textContent: e.message })); return; }
  const g = (kind, coordinates) => ({ type: 'Feature', properties: { kind }, geometry: { type: 'LineString', coordinates } });
  const dot = coordinates => ({ type: 'Feature', properties: {}, geometry: { type: 'Point', coordinates } });
  const parts = [dot([lng, lat])];
  if (t.drop) parts.push(g('drop', t.drop));
  if (t.route) parts.push(g(t.quality === 'street' ? 'guess' : 'route', t.route));
  if (t.substation) parts.push(dot(t.substation.coordinates));
  map.getSource('trace').setData(fc(parts));
  const text = { street: 'Estimate only. No local line to this house is in the public map data, so the dashed path follows the streets to the nearest mapped substation. The real cables may run elsewhere or come from another substation.',
    traced: 'Estimated from mapped lines. The utility’s real switching may differ.',
    line_only: 'The nearest line is mapped, but not all the way to a substation. The nearest substation is shown.',
    unmapped: 'No local line is mapped near this house. The nearest substation is shown.' }[t.quality];
  const km = m => m == null ? null : m < 1000 ? `${m} m` : `${(m / 1000).toFixed(1)} km`;
  const kvText = v => v ? v.split(';').map(x => `${x / 1000} kV`).join(' / ') : null;
  showDetail(el('h2', { textContent: 'House trace' }), el('p', { className: 'quiet', textContent: text }),
    facts([['House to line', km(t.drop_m)], ['Local line', t.line && ([t.line.name, kvText(t.line.voltage)].filter(Boolean).join(', ') || 'Unnamed')],
      ['Route length', km(t.route_m)], ['Substation', t.substation ? t.substation.name || 'Unnamed' : 'None mapped nearby'],
      ['Substation voltage', t.substation && kvText(t.substation.voltage)]]));
  if (parts.length > 1) { const box = new maplibregl.LngLatBounds(); for (const f of parts) for (const c of f.geometry.type === 'Point' ? [f.geometry.coordinates] : f.geometry.coordinates) box.extend(c);
    const wide = innerWidth > 760; map.fitBounds(box, { padding: wide ? { top: 80, bottom: 80, left: 400, right: 80 } : { top: 70, bottom: innerHeight * 0.55, left: 30, right: 30 }, pitch: 45, maxZoom: 16, duration: calm ? 0 : 1600 }); }
}

/* ---------- interaction ---------- */
map.on('click', e => {
  if (tracing) return traceHouse(e.lngLat.lng, e.lngLat.lat);
  const near = [[e.point.x - 5, e.point.y - 5], [e.point.x + 5, e.point.y + 5]];
  const hit = map.queryRenderedFeatures(near, { layers: ['mark', 'outage-area'] })[0];
  if (hit) { const o = outages.find(x => x.properties.id === hit.properties.id); if (o) return pick(o, map.getZoom() < LINE_ZOOM); }
  const line = map.queryRenderedFeatures(near, { layers: ['line', 'substation-dot', 'substation'] })[0];
  if (line) { const p = line.properties, sub = line.layer.id !== 'line'; selected = null;
    showDetail(el('h2', { textContent: sub ? p.name || 'Unnamed substation' : lineName(p) }), facts([['Type', sub ? 'Substation' : (p.type || 'line').replace('_', ' ')], ['Operator', p.operator], ['Voltage', p.voltage && `${p.voltage} kV`], ['Circuits', p.circuits && String(p.circuits)]])); }
});
for (const l of ['mark', 'line', 'outage-area', 'substation-dot']) {
  map.on('mouseenter', l, () => { if (!tracing) map.getCanvas().style.cursor = 'pointer'; });
  map.on('mouseleave', l, () => { if (!tracing) map.getCanvas().style.cursor = ''; });
}
$('search').onsubmit = async e => {
  e.preventDefault(); $('results').replaceChildren(el('li', { className: 'quiet', textContent: 'Searching…' }));
  try {
    const rows = await api(`/api/search?q=${encodeURIComponent($('q').value)}`);
    $('results').replaceChildren(...(rows.length ? rows.map(r => el('li', {}, el('button', { type: 'button', textContent: r.name, onclick: () => { $('results').replaceChildren(); traceHouse(r.lon, r.lat); } })))
      : [el('li', { className: 'quiet', textContent: 'No match in Canada. Try adding the city.' })]));
  } catch (err) { $('results').replaceChildren(el('li', { className: 'quiet', textContent: err.message })); }
};
function openPanel(on) { $('body').hidden = !on; $('collapse').textContent = on ? 'Hide' : 'Show'; $('collapse').setAttribute('aria-expanded', on); }
$('collapse').onclick = () => openPanel($('body').hidden);
for (const b of document.querySelectorAll('[data-base]')) b.onclick = () => {
  const sat = b.dataset.base === 'satellite';
  document.querySelectorAll('[data-base]').forEach(x => x.setAttribute('aria-pressed', x === b));
  map.setLayoutProperty('satellite', 'visibility', sat ? 'visible' : 'none');
  for (const id of DARK) map.setLayoutProperty(id, 'visibility', sat ? 'none' : 'visible');
};
$('tilt').onclick = () => map.easeTo({ pitch: map.getPitch() > 20 ? 0 : 60, duration: calm ? 0 : 700 });
map.on('pitchend', () => $('tilt').setAttribute('aria-pressed', map.getPitch() > 20));
$('home').onclick = () => map.fitBounds(CANADA, { padding: homePad(), pitch: 0, bearing: 0, duration: calm ? 0 : 2000 });

map.on('load', () => {
  map.setTerrain({ source: 'terrain', exaggeration: 1.2 });
  loadOutages(); setInterval(loadOutages, 60000);
});
// Recompute as tiles arrive, not only on idle: one slow source can delay idle.
let pending;
const soon = () => { pending ??= setTimeout(() => { pending = null; refreshLocal(); }, 250); };
map.on('idle', soon); map.on('moveend', soon);
map.on('sourcedata', e => { if (e.sourceId === 'power') soon(); });
window.gridMap = map;
