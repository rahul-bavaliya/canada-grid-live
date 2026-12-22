import test from 'node:test';
import assert from 'node:assert/strict';
import { estimateLocal, insideOutages } from '../web/estimate.js';
const L = (coordinates, properties = {}) => ({ properties, geometry: { type: 'LineString', coordinates } });
const house = (x, y, r = 0.0001) => ({ properties: {}, geometry: { type: 'Polygon', coordinates: [[[x - r, y - r], [x + r, y - r], [x + r, y + r], [x - r, y + r], [x - r, y - r]]] } });
const base = { bounds: [-104.6, 50.44, -104.58, 50.45], lines: [], substations: [], drops: true };
const street = L([[-104.6, 50.445], [-104.58, 50.445]], { class: 'minor' });
const kinds = r => r.map(f => f.properties.kind).sort();
test('street with a house gets a line and a drop', () => {
  const r = estimateLocal({ ...base, streets: [street], buildings: [house(-104.59, 50.4453)] });
  assert.deepEqual(kinds(r), ['drop', 'local']);
  assert.ok(Math.abs(r[0].geometry.coordinates[1][1] - 50.445) < 1e-9);
});
test('empty streets, highways and footpaths get nothing', () => {
  assert.equal(estimateLocal({ ...base, streets: [street], buildings: [] }).length, 0);
  for (const c of ['motorway', 'path', 'rail']) assert.equal(estimateLocal({ ...base, streets: [L(street.geometry.coordinates, { class: c })], buildings: [house(-104.59, 50.4453)] }).length, 0);
});
test('a real mapped local line replaces the estimate; transmission does not', () => {
  const real = v => L([[-104.6, 50.4451], [-104.58, 50.4451]], { voltage: v });
  assert.deepEqual(kinds(estimateLocal({ ...base, lines: [real(25)], streets: [street], buildings: [house(-104.59, 50.4453)] })), ['drop']);
  assert.deepEqual(kinds(estimateLocal({ ...base, lines: [real(230)], streets: [street], buildings: [house(-104.59, 50.4453)] })), ['drop', 'local']);
});
test('duplicates and sheds are ignored, substations tie in', () => {
  const h = house(-104.59, 50.4453), sub = { properties: {}, geometry: { type: 'Point', coordinates: [-104.595, 50.4455] } };
  const r = estimateLocal({ ...base, substations: [sub], streets: [street, street], buildings: [h, h, house(-104.588, 50.4453, 0.00001)] });
  assert.deepEqual(kinds(r), ['drop', 'local', 'local']);
});
test('dense city view stays fast', () => {
  const streets = [], buildings = [];
  for (let i = 0; i < 60; i++) { streets.push(L(Array.from({ length: 40 }, (_, k) => [-104.6 + k * 0.0005, 50.44 + i * 0.00017]), { class: 'minor' }));
    for (let j = 0; j < 100; j++) buildings.push(house(-104.6 + j * 0.0002, 50.44008 + i * 0.00017)); }
  const t = performance.now(); estimateLocal({ ...base, streets, buildings }); const ms = performance.now() - t;
  console.log(`6000 buildings: ${ms.toFixed(0)} ms`); assert.ok(ms < 1500);
});
test('only the part of a line inside the outage is marked', () => {
  const ring = [[0.001, -1], [0.002, -1], [0.002, 1], [0.001, 1], [0.001, -1]];
  const r = insideOutages([[[0, 0], [0.003, 0]], [[0.005, 0], [0.006, 0]]], [ring]);
  assert.equal(r.length, 1);
  assert.ok(Math.abs(r[0][0][0] - 0.001) < 1e-4 && Math.abs(r[0].at(-1)[0] - 0.002) < 1e-4);
});
test('a back lane wins over a closer street; driveways do not', () => {
  const lane = p => L([[-104.6, 50.4456], [-104.58, 50.4456]], { class: 'service', ...p });
  const near = [house(-104.59, 50.44525)];                       // 28 m from the street, 39 m from the lane
  const y = r => r.find(f => f.properties.kind === 'drop').geometry.coordinates[1][1];
  const back = estimateLocal({ ...base, streets: [street, lane({ service: 'alley' })], buildings: near });
  assert.ok(Math.abs(y(back) - 50.4456) < 1e-9);
  assert.equal(back.filter(f => f.properties.kind === 'local').length, 1);   // nothing drawn on the street
  assert.ok(Math.abs(y(estimateLocal({ ...base, streets: [street, lane({ service: 'driveway' })], buildings: near })) - 50.445) < 1e-9);
});
