import assert from "node:assert/strict";
import { test } from "node:test";

import { pieces } from "../../app/dashboard/js/graphs.js";
import { History, SPAN } from "../../app/dashboard/js/history.js";

const NOW = 1_000_000_000;
const see = (history, now, ...objects) => history.add({ camera_id: 1, detections: objects.map(([name, score]) => ({ class: name, score })) }, now);

test("each second keeps the picture with the most objects of a kind", () => {
  const history = new History();
  see(history, NOW, ["box", 0.9], ["box", 0.6]);
  see(history, NOW + 400, ["box", 0.9]);
  see(history, NOW + 1000, ["box", 0.9], ["bin", 0.8]);
  const lanes = history.lanes(1, { now: NOW + 1000 });
  assert.deepEqual(lanes.map(({ name, points }) => [name, points.slice(-3)]), [
    ["box", [null, 2, 1]],
    ["bin", [null, 0, 1]],
  ]);
  assert.equal(lanes[0].points.length, SPAN);
});

test("the smallest score is asked later, and a kind below it has no lane", () => {
  const history = new History();
  see(history, NOW, ["box", 0.9], ["box", 0.6], ["bin", 0.55]);
  const lanes = history.lanes(1, { min: 0.7, now: NOW });
  assert.deepEqual(lanes.map(({ name, points }) => [name, points.at(-1)]), [["box", 1]]);
});

test("a second without any event is a gap, and an empty picture is a zero", () => {
  const history = new History();
  see(history, NOW, ["box", 0.9]);
  see(history, NOW + 2000);
  assert.deepEqual(history.lanes(1, { now: NOW + 3000 })[0].points.slice(-4), [1, null, 0, null]);
  assert.deepEqual(history.lanes(2, { now: NOW }), [], "another camera");
});

test("what is older than the span goes away", () => {
  const history = new History();
  see(history, NOW, ["box", 0.9]);
  assert.equal(history.lanes(1, { now: NOW + (SPAN - 1) * 1000 }).length, 1);
  assert.equal(history.lanes(1, { now: NOW + SPAN * 1000 }).length, 0);
  see(history, NOW + SPAN * 1000, ["bin", 0.9]);
  assert.deepEqual(history.lanes(1, { now: NOW + SPAN * 1000 }).map((lane) => lane.name), ["bin"]);
});

test("events that make no sense are left out", () => {
  const history = new History();
  history.add(null, NOW);
  history.add({ camera_id: 1 }, NOW);
  see(history, NOW, [7, 0.9], ["box", "high"]);
  assert.deepEqual(history.lanes(1, { now: NOW }), []);
});

test("a line is cut where nothing is known", () => {
  assert.deepEqual(pieces([null, 1, 0, null, null, 2]), [[[1, 1], [2, 0]], [[5, 2]]]);
  assert.deepEqual(pieces([null, null]), []);
});
