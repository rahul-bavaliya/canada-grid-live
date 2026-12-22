import test from 'node:test';
import assert from 'node:assert/strict';
import { findSuspects } from '../web/suspects.js';
const line = (id, coordinates, p = {}) => ({ id, properties: p, geometry: { type: 'LineString', coordinates } });
const area = (customers = 20) => ({ properties: { precision: 'area', customers }, geometry: { type: 'Polygon', coordinates: [[[-104, 50], [-103.99, 50], [-103.99, 50.01], [-104, 50.01], [-104, 50]]] } });
const through = line(1, [[-104.05, 50.005], [-103.95, 50.005]], { voltage: 230 });
const local = line(2, [[-103.998, 50.002], [-103.992, 50.002], [-103.9, 50.002], [-103.8, 50.002]], { voltage: 25 });
const far = line(3, [[-103.5, 50], [-103.4, 50]], {});
test('area: local line first, transmission is only passing through, far line excluded', () => {
  const s = findSuspects(area(), [through, far, local]);
  assert.deepEqual(s.map(x => [x.key, x.grade]), [[2, 'likely'], [1, 'possible']]);
  assert.equal(s[0].parts[0].length, 3);            // segment beyond the area is dropped
});
test('very large outages make transmission a likely suspect', () => assert.equal(findSuspects(area(9000), [through])[0].grade, 'likely'));
test('point: uses radius', () => {
  const o = { properties: { precision: 'point' }, geometry: { type: 'Point', coordinates: [-103.995, 50.003] } };
  assert.deepEqual(findSuspects(o, [far, local, through]).map(x => x.key), [2, 1]);
});
test('region-only outages never blame a line', () => assert.equal(findSuspects({ properties: { precision: 'region' }, geometry: { type: 'Point', coordinates: [-104, 50] } }, [local]).length, 0));
