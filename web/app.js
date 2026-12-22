import { findSuspects } from './suspects.js';
import { estimateLocal, insideOutages } from './estimate.js';
import { findNew, inBox, makeState, span } from './alerts.js';

const $ = id => document.getElementById(id);
const HOME = [[-135, 25], [-55, 62]];
const EMPTY = { type: 'FeatureCollection', features: [] };
const LINE_ZOOM = 9;                 // local lines only exist in tiles from about here
const LOCAL_ZOOM = 14;               // street-level estimates appear from here
const DROP_ZOOM = 15;                // and a line to every building from here
const OFFICIAL_ZOOM = 11.5;          // utility-published lines appear from here
const POLL_MS = 30000;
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
  container: 'map', hash: true, maxPitch: 80, bounds: HOME, fitBoundsOptions: { padding: homePad() }, attributionControl: false,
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
      trace: { type: 'geojson', data: EMPTY }, local: { type: 'geojson', data: EMPTY, tolerance: 0.2 },
      official: { type: 'geojson', data: EMPTY, tolerance: 0.2, attribution: 'Local lines: utilities named in the panel' },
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
        paint: { 'fill-color': '#ff4a32', 'fill-opacity': ['case', ['get', 'approx'], 0.12, 0.32] } },
      { id: 'outage-edge', type: 'line', source: 'outages', filter: ['!=', ['geometry-type'], 'Point'],
        paint: { 'line-color': '#ff8a78', 'line-width': ['case', ['get', 'approx'], 1, 2.4] } },
      { id: 'local-case', type: 'line', source: 'local', filter: ['==', ['get', 'kind'], 'local'], minzoom: LOCAL_ZOOM,
        paint: { 'line-color': '#0f1c22', 'line-opacity': 0.55, 'line-width': ['interpolate', ['linear'], ['zoom'], 14, 2.6, 17, 5] } },
      { id: 'local', type: 'line', source: 'local', filter: ['==', ['get', 'kind'], 'local'], minzoom: LOCAL_ZOOM,
        paint: { 'line-color': '#d2f25a', 'line-width': ['interpolate', ['linear'], ['zoom'], 14, 1.2, 17, 2.6], 'line-dasharray': [3, 1.5] } },
      { id: 'local-drop', type: 'line', source: 'local', filter: ['==', ['get', 'kind'], 'drop'], minzoom: DROP_ZOOM,
        paint: { 'line-color': '#d2f25a', 'line-opacity': 0.8, 'line-width': ['interpolate', ['linear'], ['zoom'], 15, 0.6, 18, 1.6] } },
      { id: 'local-out', type: 'line', source: 'local', filter: ['==', ['get', 'kind'], 'out'], minzoom: LOCAL_ZOOM,
        paint: { 'line-color': '#ff4a32', 'line-width': ['interpolate', ['linear'], ['zoom'], 14, 2.4, 17, 4.5], 'line-dasharray': [3, 1.5] } },
      { id: 'corridor', type: 'fill', source: 'official', filter: ['==', ['get', 'kind'], 'corridor'],
        paint: { 'fill-color': '#45b4e8', 'fill-opacity': 0.22, 'fill-outline-color': '#9fe0ff' } },
      { id: 'official-case', type: 'line', source: 'official', filter: ['!=', ['geometry-type'], 'Polygon'], layout: { 'line-join': 'round' },
        paint: { 'line-color': '#04121a', 'line-opacity': 0.65, 'line-width': ['interpolate', ['linear'], ['zoom'], 12, 1.6, 17, ['match', ['get', 'kind'], ['secondary', 'service'], 3.6, 6]] } },
      { id: 'official', type: 'line', source: 'official', filter: ['!=', ['geometry-type'], 'Polygon'], layout: { 'line-join': 'round' },
        paint: { 'line-color': ['match', ['get', 'kind'], 'transmission', '#9fe0ff', ['secondary', 'service'], '#8ce0c0', '#45b4e8'],
          'line-width': ['interpolate', ['linear'], ['zoom'], 12, ['match', ['get', 'kind'], 'transmission', 1.6, 0.9], 17, ['match', ['get', 'kind'], ['secondary', 'service'], 1.8, 3.6]] } },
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
      { id: 'mark-time', type: 'symbol', source: 'marks', minzoom: 9, filter: ['!=', ['get', 'since'], ''],
        layout: { 'text-field': ['get', 'since'], 'text-font': font, 'text-size': 12, 'text-anchor': 'top', 'text-offset': [0, 1.3], 'text-optional': true },
        paint: { 'text-color': '#ffffff', 'text-halo-color': '#0f1c22', 'text-halo-width': 1.6 } },
      { id: 'damage', type: 'symbol', source: 'marks', filter: ['==', ['get', 'damage'], true],
        layout: { 'text-field': '!  Wire damage', 'text-font': ['Noto Sans Bold'], 'text-size': 13, 'text-anchor': 'left', 'text-offset': [0.9, 0], 'text-optional': true },
        paint: { 'text-color': '#ffffff', 'text-halo-color': '#b3200c', 'text-halo-width': 3 } },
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
const fly = (center, zoom, pitch = 55) => map.flyTo({ center, zoom, pitch, offset: innerWidth > 760 ? [175, 0] : [0, -innerHeight * 0.22], duration: calm ? 0 : 2600 });
const when = iso => iso ? new Date(iso).toLocaleString('en-CA', { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit', timeZoneName: 'short' }) : null;
// 'Since' and 'back by' for one outage, in the viewer's own time zone.
const times = p => [p.start ? `Since ${when(p.start)}` : 'Start time not published', p.etr && `${Date.parse(p.etr) < Date.now() ? 'was expected back' : 'expected back'} ${when(p.etr)}`].filter(Boolean).join(', ');
const num = n => n.toLocaleString('en-CA');
const people = p => p.customers_text ? `${p.customers_text} customers` : p.customers == null ? 'Customer count not published' : `${num(p.customers)} customer${p.customers === 1 ? '' : 's'}`;
const lineName = p => [p.name || ({ cable: 'Underground cable', minor_cable: 'Underground cable', minor_line: 'Distribution line' }[p.type] ?? 'Unnamed line'),
  p.voltage ? `${p.voltage} kV` : 'voltage not mapped'].join(', ');
const officialName = p => `${p.owner} ${{ transmission: 'transmission line', primary: 'distribution line', secondary: 'low-voltage line', service: 'service wire to a building', corridor: 'feeder corridor' }[p.kind]}`;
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

// Marker-only outages get a rough circle, drawn fainter than a published area.
const circle = ([x, y], r) => ({ type: 'Polygon', coordinates: [Array.from({ length: 49 }, (_, i) => { const a = i / 24 * Math.PI;
  return [x + r * Math.cos(a) / (111320 * Math.cos(y * Math.PI / 180)), y + r * Math.sin(a) / 110540]; })] });
const areaOf = o => o.geometry.type === 'Point' ? { ...o, geometry: circle(o.geometry.coordinates, 400), properties: { ...o.properties, approx: true } } : { ...o, properties: { ...o.properties, approx: false } };
const outageRings = () => outages.filter(o => o.properties.precision === 'area').flatMap(o => o.geometry.type === 'Polygon' ? [o.geometry.coordinates[0]] : o.geometry.coordinates.map(p => p[0]));

/* ---------- outages ---------- */
let outages = [], feeds = {}, selected = null, checked = 0, loading = false;

async function loadOutages() {
  if (loading) return;
  loading = true;
  let data;
  try { data = await api('/api/outages'); } catch { $('live').textContent = 'Connection lost. Retrying every 30 seconds.'; $('live').className = 'bad'; return; } finally { loading = false; }
  const alerted = raiseAlerts(data);
  if (checked && data.checked > checked) {
    const was = new Set(outages.map(o => o.properties.id)), now = new Set(data.features.map(o => o.properties.id));
    const added = [...now].filter(i => !was.has(i)).length, gone = [...was].filter(i => !now.has(i)).length;
    if (!alerted && (added || gone)) toast([added && `${added} new outage${added > 1 ? 's' : ''}`, gone && `${gone} no longer listed`].filter(Boolean).join(', '));
  }
  checked = data.checked; tick();
  outages = data.features; feeds = Object.fromEntries(data.feeds.map(f => [f.id, f]));
  map.getSource('outages').setData(fc(outages.filter(o => o.geometry && o.properties.precision !== 'region').map(areaOf)));
  map.getSource('marks').setData(fc(outages.filter(o => o.geometry).map(o => ({ type: 'Feature', geometry: { type: 'Point', coordinates: anchor(o.geometry) }, properties: { ...o.properties, since: o.properties.start ? `Off since ${when(o.properties.start)}` : '' } }))));

  const up = data.feeds.filter(f => f.ok).length;
  $('total').textContent = num(outages.reduce((s, o) => s + (feeds[o.properties.feed].stale ? 0 : o.properties.customers || 0), 0));
  $('count').textContent = `${num(outages.length)} outages from ${up} of ${data.feeds.length} connected utilities.` + data.feeds.filter(f => f.stale).map(f => ` ${f.name} data stopped updating ${when(f.as_of)}, so its customers are not counted.`).join('');
  const hurt = outages.filter(o => o.properties.damage);
  $('damage').hidden = !hurt.length;
  $('damagelist').replaceChildren(...hurt.map(row));
  $('feeds').replaceChildren(...[...data.feeds].sort((a, b) => a.name.localeCompare(b.name)).map(f => el('li', {}, el('span', { textContent: f.name }),
    el('span', { className: f.ok && !f.stale ? 'quiet' : 'bad', textContent: f.ok ? `${f.count} outage${f.count === 1 ? '' : 's'}${f.stale ? ', old data' : ''}${f.upcoming ? `, ${f.upcoming} planned later` : ''}` : f.count ? `${f.count}, not updating` : 'No connection' }))));
  const top = outages.filter(o => !feeds[o.properties.feed].stale).sort((a, b) => (b.properties.customers || 0) - (a.properties.customers || 0)).slice(0, 25);
  $('list').replaceChildren(...top.map(row));
  if (selected) { selected = outages.find(o => o.properties.id === selected.properties.id) || null; if (!selected) { $('detail').hidden = true; toast('That outage is no longer listed.'); } }
  localKey = '';
  refreshLocal(); refreshEstimate();
}

function row(o) {
  const p = o.properties;
  return el('li', {}, el('button', { onclick: () => pick(o, true) }, el('b', { textContent: p.customers == null ? '–' : num(p.customers) }),
      el('span', {}, p.area || feeds[p.feed].province, el('small', { textContent: [p.utility || feeds[p.feed].name, p.cause].filter(Boolean).join(', ') }), el('small', { className: 'time', textContent: times(p) }))));
}

/* ---------- alerts for new outages ---------- */
const saved = (k, v) => { try { if (v === undefined) return JSON.parse(localStorage.getItem(k)); localStorage.setItem(k, JSON.stringify(v)); } catch { return null; } };
const seen = makeState();
let alertLog = [], unread = 0, notify = !!saved('notify'), watch = saved('watch');
const canNotify = 'Notification' in window && 'serviceWorker' in navigator;
const alertsOn = () => canNotify && notify && Notification.permission === 'granted';

function raiseAlerts(data) {
  const fresh = findNew(seen, data.features, data.feeds).filter(o => inBox(o, watch));
  if (!fresh.length) return false;
  feeds = Object.fromEntries(data.feeds.map(f => [f.id, f]));
  fresh.sort((a, b) => (b.properties.customers || 0) - (a.properties.customers || 0));
  alertLog = [...fresh.map(o => ({ o, at: Date.now() })), ...alertLog].slice(0, 50);
  unread += fresh.length;
  drawAlerts();
  const place = p => p.area || feeds[p.feed].province, first = fresh[0].properties;
  const title = fresh.length === 1 ? `New outage: ${place(first)}` : `${fresh.length} new outages`;
  toast(fresh.length === 1 ? `${title}, ${people(first)}` : `${title}, largest: ${place(first)}`);
  if (alertsOn()) {
    const body = fresh.slice(0, 3).map(({ properties: p }) => `${p.utility || feeds[p.feed].name}, ${place(p)}: ${people(p)}. ${times(p)}`).join('\n');
    navigator.serviceWorker.ready.then(r => r.showNotification(title, { body, tag: first.id, data: { id: first.id } })).catch(() => {});
  }
  return true;
}

function drawAlerts() {
  $('alertcount').hidden = !unread; $('alertcount').textContent = num(unread);
  document.title = (unread ? `(${unread}) ` : '') + 'Grid Live: Canada and US';
  $('alertlist').replaceChildren(...alertLog.map(({ o, at }) => { const li = row(o); li.querySelector('span').append(el('small', { className: 'time', textContent: `Alert received ${when(at)}` })); return li; }));
  $('noalerts').hidden = !!alertLog.length;
  $('clearalerts').hidden = !alertLog.length;
  $('notify').setAttribute('aria-pressed', alertsOn());
  $('notify').textContent = alertsOn() ? 'Notifications are on' : 'Turn on notifications';
  $('watch').textContent = watch ? 'Change to the area on screen' : 'Only watch the area on screen';
  $('unwatch').hidden = !watch;
  $('alertscope').textContent = (watch ? 'Watching the area you chose.' : 'Watching everywhere in Canada and the US.') + ' Keep this page open to get alerts.';
}
$('notify').onclick = async () => {
  if (!canNotify) return toast('This browser has no notifications. On iPhone, add this page to your Home Screen first.');
  if (alertsOn()) notify = false;
  else if (await Notification.requestPermission() !== 'granted') return toast('Notifications are blocked. Allow them for this site in your browser settings.');
  else { notify = true; await navigator.serviceWorker.register('/sw.js'); }
  saved('notify', notify); drawAlerts();
};
$('watch').onclick = () => { const b = map.getBounds(); watch = [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()]; saved('watch', watch); drawAlerts(); toast('Alerts now cover only the area on screen.'); };
$('unwatch').onclick = () => { watch = null; saved('watch', null); drawAlerts(); };
$('clearalerts').onclick = () => { alertLog = []; unread = 0; drawAlerts(); };
$('alerts').addEventListener('click', () => { if (unread) { unread = 0; drawAlerts(); } });
if (canNotify) {
  if (alertsOn()) navigator.serviceWorker.register('/sw.js').catch(() => {});
  navigator.serviceWorker.addEventListener('message', e => { const o = outages.find(x => x.properties.id === e.data?.outage); if (o) pick(o, true); });
}
drawAlerts();

function tick() {
  if (!checked) return;
  const s = Math.max(0, Math.round(Date.now() / 1000 - checked));
  $('live').className = s > 150 ? 'bad' : 'ok';
  $('live').textContent = s > 150 ? `Last update ${Math.round(s / 60)} min ago` : `Live, checked ${s} s ago (${new Date(checked * 1000).toLocaleTimeString('en-CA', { hour: 'numeric', minute: '2-digit', second: '2-digit' })})`;
}

function pick(o, move) {
  selected = o; map.getSource('trace').setData(EMPTY); renderOutage(null);
  if (move && o.geometry) fly(anchor(o.geometry), o.properties.precision === 'region' ? 8 : 14);
  else refreshLocal();
}

function renderOutage(sus) {
  const p = selected.properties, f = { ...feeds[p.feed], name: p.utility || feeds[p.feed].name };
  let note, items = [];
  const lead = p.damage ? `${f.name} reports wire damage here. It does not say which wire. ` : '';
  if (p.precision === 'region') note = `${f.name} publishes only a general location for this one, so the line cannot be narrowed down.`;
  else if (!sus) note = 'Checking the lines in this area…';
  else if (map.getZoom() < LINE_ZOOM) note = 'Zoom in to see which lines are inside this outage.';
  else if (!sus.length) note = lead + (p.precision === 'area' ? 'No real line is mapped inside this outage. The red dashed lines are estimated local lines without power, and the fault is likely on or near one of them.' : 'No real line is mapped near this outage, and the utility published only a marker.');
  else {
    note = `${lead || `${f.name} publishes the affected location, not the broken line. `}The fault is likely on or near one of these:`;
    items = sus.slice(0, 6).map(s => { const li = el('li', { textContent: lineName(s.properties) + (s.grade === 'likely' ? '' : ' (passing through)') });
      li.style.setProperty('--c', s.grade === 'likely' ? '#ff4a32' : '#ffb03a'); return li; });
    if (sus.length > 6) items.push(el('li', { className: 'quiet', textContent: `and ${sus.length - 6} more` }));
  }
  showDetail(el('h2', { textContent: p.area || `${f.province} outage` }), el('p', { textContent: people(p) + (p.planned ? ', planned work' : '') }),
    ...(p.damage ? [el('p', { className: 'warn', textContent: 'Wire damage reported. Stay at least 10 metres away and call 911 if you see a line down.' })] : []),
    ...(p.precision === 'point' ? [el('p', { className: 'quiet', textContent: 'The circle is approximate. The utility did not publish the exact area.' })] : []),
    facts([['Utility', f.name], ['Cause', p.cause], ['Status', p.status], ['Off since', when(p.start) || 'Not published'],
      ['Off for', p.start && Date.parse(p.start) < Date.now() && span(Date.now() - Date.parse(p.start))],
      [p.etr && Date.parse(p.etr) < Date.now() ? 'Was expected back' : 'Expected back', when(p.etr) || 'Not published'],
      ['Utility data from', when(p.as_of)], ['Data checked', when((f.updated || checked) * 1000)]]),
    ...(f.stale ? [el('p', { className: 'warn', textContent: 'This data is old. Power may already be back.' })] : []),
    ...(p.time_note ? [el('p', { className: 'quiet', textContent: p.time_note })] : []),
    el('h2', { textContent: 'Possible broken lines' }), el('p', { className: 'quiet', textContent: note }), el('ul', {}, ...items));
}

/* ---------- things computed from the tiles in view ---------- */
let lastKey = '';
function refreshLocal() {
  if (!map.getSource('suspects')) return;
  const z = map.getZoom(), marks = [], near = z >= LINE_ZOOM;
  if (near) {
    const lines = [...map.querySourceFeatures('power', { sourceLayer: 'power_line' }), ...officialLines.map(f => ({ ...f, id: f.properties.id, properties: { ...f.properties, name: officialName(f.properties), type: 'line' } }))];
    const b = map.getBounds();
    for (const o of outages) {
      if (!o.geometry || (!b.contains(anchor(o.geometry)) && o !== selected)) continue;
      const sus = findSuspects(o, lines);
      const shape = areaOf(o).geometry, rings = shape.type === 'Polygon' ? [shape.coordinates[0]] : shape.coordinates.map(p => p[0]);
      for (const s of sus) { const cut = insideOutages(s.parts, rings); marks.push({ type: 'Feature', geometry: { type: 'MultiLineString', coordinates: cut.length ? cut : s.parts }, properties: { grade: s.grade } }); }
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
  if (z >= 15) for (const f of officialPoles) {
    const [x, y] = f.geometry.coordinates, dx = 0.25 / (111320 * Math.cos(y * Math.PI / 180)), dy = 0.25 / 110540;
    towers.push({ type: 'Feature', properties: { h: 11 }, geometry: { type: 'Polygon', coordinates: [[[x - dx, y - dy], [x + dx, y - dy], [x + dx, y + dy], [x - dx, y + dy], [x - dx, y - dy]]] } });
  }
  // Only push changed data: setData triggers another idle event.
  const key = JSON.stringify([marks, towers.length, towers[0]?.geometry]);
  if (key === lastKey) return;
  lastKey = key;
  map.getSource('suspects').setData(fc(marks)); map.getSource('towers').setData(fc(towers));
}

/* ---------- utility-published local lines ---------- */
const lineTiles = new Map();         // "z/x/y" -> tile, or null while loading
let officialKey = '', officialLines = [], officialPoles = [];
let areas = [];                      // boxes where some utility publishes lines
api('/api/coverage').then(a => { areas = a; soon(); }, () => {});
const centreTile = z => { const c = map.getCenter(), n = 2 ** z, r = c.lat * Math.PI / 180; return [(c.lng + 180) / 360 * n, (1 - Math.asinh(Math.tan(r)) / Math.PI) / 2 * n]; };
function officialCovers() {
  const [x, y] = centreTile(14).map(Math.floor), t = lineTiles.get(`14/${x}/${y}`) || lineTiles.get(`12/${x >> 2}/${y >> 2}`);
  return Boolean(t && t.features.length);
}
function refreshOfficial() {
  if (!map.getSource('official')) return;
  const zoom = map.getZoom(), keys = [];
  if (zoom >= OFFICIAL_ZOOM) {
    const z = zoom >= 14 ? 14 : 12, n = 2 ** z, b = map.getBounds(), [cx, cy] = centreTile(z);
    const tx = lng => (lng + 180) / 360 * n, ty = lat => (1 - Math.asinh(Math.tan(lat * Math.PI / 180)) / Math.PI) / 2 * n;
    for (let x = Math.floor(tx(b.getWest())); x <= tx(b.getEast()); x++) for (let y = Math.floor(ty(b.getNorth())); y <= ty(b.getSouth()); y++) {
      const w = x / n * 360 - 180, e = (x + 1) / n * 360 - 180;
      const lat = t => Math.atan(Math.sinh(Math.PI * (1 - 2 * t / n))) * 180 / Math.PI;
      if (areas.some(p => w < p[2] && e > p[0] && lat(y + 1) < p[3] && lat(y) > p[1])) keys.push([Math.hypot(x + 0.5 - cx, y + 0.5 - cy), `${z}/${x}/${y}`]);
    }
    keys.sort((a, c) => a[0] - c[0]).splice(16);    // nearest tiles first; a tilted view can see very far
  }
  for (const [, k] of keys) if (!lineTiles.has(k)) {
    lineTiles.set(k, null);
    api(`/api/lines/${k}`).then(t => {
      lineTiles.set(k, t);
      if (t.failed.length) setTimeout(() => lineTiles.delete(k), 30000);
    }, () => setTimeout(() => lineTiles.delete(k), 30000)).then(soon);
  }
  if (lineTiles.size > 200) for (const k of [...lineTiles.keys()].slice(0, 80)) if (!keys.some(q => q[1] === k)) lineTiles.delete(k);
  const ready = keys.map(k => k[1]).filter(k => lineTiles.get(k)), sig = ready.sort().join();
  $('linestatus').hidden = zoom < OFFICIAL_ZOOM || !keys.length;
  $('linestatus').textContent = keys.some(([, k]) => !lineTiles.get(k)) ? 'Loading utility line data…' : officialKey === sig ? $('linestatus').textContent : '';
  if (sig === officialKey) return;
  officialKey = sig;
  const all = new Map(ready.flatMap(k => lineTiles.get(k).features).map(f => [f.properties.id, f]));
  officialLines = [...all.values()].filter(f => !['pole', 'corridor'].includes(f.properties.kind));
  officialPoles = [...all.values()].filter(f => f.properties.kind === 'pole');
  map.getSource('official').setData(fc([...all.values()].filter(f => f.properties.kind !== 'pole')));
  const owners = [...new Set([...all.values()].map(f => f.properties.owner))];
  if (owners.length) $('linestatus').textContent = `Lines published by ${owners.slice(0, 4).join(', ')}${owners.length > 4 ? ' and others' : ''}.`;
}

/* ---------- estimated neighbourhood lines ---------- */
let showLocal = false, localKey = '';
function refreshEstimate() {
  if (!map.getSource('local')) return;
  const z = map.getZoom(), on = showLocal && z >= LOCAL_ZOOM && !officialCovers();
  let features = [];
  if (on) {
    const b = map.getBounds(), c = map.getCenter();
    // A tilted view can reach the horizon; keep the work to about 3 km around the centre.
    const dy = 0.027, dx = dy / Math.cos(c.lat * Math.PI / 180), q = sourceLayer => map.querySourceFeatures('base', { sourceLayer });
    features = estimateLocal({
      streets: q('transportation'), buildings: q('building'),
      lines: map.querySourceFeatures('power', { sourceLayer: 'power_line' }),
      substations: map.querySourceFeatures('power', { sourceLayer: 'power_substation_point' }),
      bounds: [Math.max(b.getWest(), c.lng - dx), Math.max(b.getSouth(), c.lat - dy), Math.min(b.getEast(), c.lng + dx), Math.min(b.getNorth(), c.lat + dy)],
      drops: z >= DROP_ZOOM,
    });
  }
  const rings = features.length ? outageRings() : [];
  if (rings.length) for (const c of insideOutages(features.map(f => f.geometry.coordinates), rings)) features.push({ type: 'Feature', properties: { kind: 'out' }, geometry: { type: 'LineString', coordinates: c } });
  const at = f => f?.geometry.coordinates[0].map(v => v.toFixed(5));
  const key = `${features.length}|${at(features[0])}|${at(features.at(-1))}`;
  if (key === localKey) return;
  localKey = key;
  map.getSource('local').setData(fc(features));
}
$('local').onclick = () => { showLocal = !showLocal; $('local').setAttribute('aria-pressed', showLocal); refreshEstimate(); };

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
  if (t.drop) parts.push(g(t.drop_real ? 'route' : 'drop', t.drop));
  const homeParts = [...parts];
  for (const c of t.feeder || []) parts.push(g('route', c));
  if (t.route) parts.push(g(t.quality === 'street' ? 'guess' : 'route', t.route));
  if (t.substation) parts.push(dot(t.substation.coordinates));
  map.getSource('trace').setData(fc(parts));
  const text = { street: 'Estimate only. No local line to this house is in the public map data, so the dashed path follows streets and lanes to the nearest mapped substation. The real cables may run elsewhere or come from another substation.',
    official: `${t.drop_real ? 'This is the published service wire to the building.' : 'No service wire is published for this building, so the dashed line points to the nearest published line.'} ${t.feeder ? 'The feeder that supplies it is highlighted; zoom out to see all of it.' : ''} Underground sections are not published.`,
    underground: 'No overhead line is published within 250 m. This building is probably supplied underground, and utilities do not publish those cables.',
    traced: 'Estimated from mapped lines. The utility’s real switching may differ.',
    line_only: 'The nearest line is mapped, but not all the way to a substation. The nearest substation is shown.',
    unmapped: 'No local line is mapped near this house. The nearest substation is shown.' }[t.quality];
  const km = m => m == null ? null : m < 1000 ? `${m} m` : `${(m / 1000).toFixed(1)} km`;
  const kvText = v => v ? v.split(';').map(x => `${x / 1000} kV`).join(' / ') : null;
  showDetail(el('h2', { textContent: 'House trace' }), el('p', { className: 'quiet', textContent: text }),
    facts([['House to line', km(t.drop_m)], ['Utility', t.line?.operator], ['Local line', t.line && ([t.line.name, kvText(t.line.voltage)].filter(Boolean).join(', ') || 'Unnamed')],
      ['Route length', km(t.route_m)], ['Substation', t.substation ? t.substation.name || 'Unnamed' : t.quality === 'official' || t.quality === 'underground' ? null : 'None mapped nearby'],
      ['Substation voltage', t.substation && kvText(t.substation.voltage)]]));
  if (parts.length > 1) { const box = new maplibregl.LngLatBounds(); for (const f of t.feeder ? homeParts : parts) for (const c of f.geometry.type === 'Point' ? [f.geometry.coordinates] : f.geometry.coordinates) box.extend(c);
    const wide = innerWidth > 760; map.fitBounds(box, { padding: wide ? { top: 80, bottom: 80, left: 400, right: 80 } : { top: 70, bottom: innerHeight * 0.55, left: 30, right: 30 }, pitch: 45, maxZoom: t.feeder ? 17.5 : 16, duration: calm ? 0 : 1600 }); }
}

/* ---------- interaction ---------- */
map.on('click', e => {
  if (tracing) return traceHouse(e.lngLat.lng, e.lngLat.lat);
  const near = [[e.point.x - 5, e.point.y - 5], [e.point.x + 5, e.point.y + 5]];
  const hit = map.queryRenderedFeatures(near, { layers: ['mark', 'outage-area'] })[0];
  if (hit) { const o = outages.find(x => x.properties.id === hit.properties.id); if (o) return pick(o, map.getZoom() < LINE_ZOOM); }
  const line = map.queryRenderedFeatures(near, { layers: ['line', 'substation-dot', 'substation'] })[0];
  const real = !line && map.queryRenderedFeatures(near, { layers: ['official', 'corridor'] })[0];
  if (real) { const p = real.properties; selected = null;
    return showDetail(el('h2', { textContent: officialName(p) }), facts([['Voltage', p.voltage && `${p.voltage} kV`], ['Feeder', p.feeder], ['Construction', p.build]]),
      el('p', { className: 'quiet', textContent: p.kind === 'corridor' ? 'Ontario publishes a band around each feeder, not the exact wire. Never use this for digging or safety clearances.' : 'Published by the utility on a public map. Some sections, often underground, may be missing. Never use this for digging or safety clearances.' })); }
  if (!line && map.queryRenderedFeatures(near, { layers: ['local', 'local-drop'] }).length) { selected = null;
    showDetail(el('h2', { textContent: 'Estimated local line' }), el('p', { className: 'quiet', textContent: 'No real local line is mapped here. This one is a guess: along the back lane if there is one, otherwise along the street. The real wires may run elsewhere. Never use it for digging or safety.' }),
    el('p', {}, el('a', { href: `https://www.openstreetmap.org/edit#map=19/${e.lngLat.lat.toFixed(5)}/${e.lngLat.lng.toFixed(5)}`, target: '_blank', rel: 'noopener', textContent: 'Know the real line? Add it on OpenStreetMap' }))); }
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
      : [el('li', { className: 'quiet', textContent: 'No match in Canada or the US. Try adding the city.' })]));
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
$('home').onclick = () => map.fitBounds(HOME, { padding: homePad(), pitch: 0, bearing: 0, duration: calm ? 0 : 2000 });

map.on('load', () => {
  map.setTerrain({ source: 'terrain', exaggeration: 1.2 });
});
// Recompute as tiles arrive, not only on idle: one slow source can delay idle.
let pending;
const soon = () => { pending ??= setTimeout(() => { pending = null; refreshOfficial(); refreshLocal(); refreshEstimate(); }, 350); };
// Outages load as soon as the style is ready, without waiting for imagery.
map.once('style.load', () => {
  loadOutages();
  setInterval(() => { if (!document.hidden || alertsOn()) loadOutages(); }, POLL_MS);
  setInterval(tick, 1000);
});
document.addEventListener('visibilitychange', () => { if (!document.hidden && checked) loadOutages(); });
map.on('idle', soon); map.on('moveend', soon);
map.on('sourcedata', e => { if (e.sourceId === 'power' || e.sourceId === 'base') soon(); });
window.gridMap = map;
