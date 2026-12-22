import test from 'node:test';
import assert from 'node:assert/strict';
import { findNew, inBox, makeState, span } from '../web/alerts.js';
const now = Date.parse('2026-12-22T17:30:00Z');
const o = (id, x = -104.5, start = '2026-12-22T17:20:00Z', feed = 'a') => ({ geometry: { type: 'Point', coordinates: [x, 50.4] }, properties: { id, feed, start } });
const ok = [{ id: 'a', ok: true }], down = [{ id: 'a', ok: false }];
const ids = l => l.map(x => x.properties.id);

test('first answer is a starting point, later additions are alerts, once', () => {
  const s = makeState();
  assert.deepEqual(findNew(s, [o('1')], ok, now), []);
  assert.deepEqual(ids(findNew(s, [o('1'), o('2', -100)], ok, now)), ['2']);
  assert.deepEqual(findNew(s, [o('1'), o('2', -100)], ok, now), []);
  findNew(s, [], ok, now);
  assert.deepEqual(findNew(s, [o('2', -100)], ok, now), [], 'flicker must not alert again');
});
test('renumbered and old outages are not new', () => {
  const s = makeState(); findNew(s, [o('1')], ok, now);
  assert.deepEqual(findNew(s, [o('99')], ok, now), []);
  assert.deepEqual(findNew(s, [o('5', -90, '2026-12-22T08:00:00Z')], ok, now), []);
  assert.deepEqual(ids(findNew(s, [o('6', -90, null)], ok, now)), ['6']);
});
test('a utility that was down does not flood alerts when it returns', () => {
  const s = makeState(); findNew(s, [], down, now);
  assert.deepEqual(findNew(s, [o('1'), o('2', -99)], ok, now), []);
});
test('moving groups are not new outages', () => {
  const s = makeState(); findNew(s, [], ok, now);
  const g = o('g', -80, null); g.properties.status = 'Group of nearby outages';
  assert.deepEqual(findNew(s, [g], ok, now), []);
});
test('watched area and durations', () => {
  assert.ok(inBox(o('1'), [-105, 50, -104, 51])); assert.ok(!inBox(o('1'), [-80, 40, -79, 44])); assert.ok(inBox(o('1'), null));
  assert.ok(!inBox({ geometry: null, properties: {} }, [-105, 50, -104, 51]));
  assert.equal(span(200 * 60000), '3 h 20 min'); assert.equal(span(1500 * 60000), '1 d 1 h');
});
