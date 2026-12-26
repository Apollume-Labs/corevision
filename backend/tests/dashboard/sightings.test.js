import assert from "node:assert/strict";
import { test } from "node:test";

import { Sightings } from "../../app/dashboard/js/sightings.js";

const seen = (ts, ...detections) => ({
  camera_id: 1,
  ts,
  detections: detections.map(([name, score, track_id = null]) => ({ class: name, score, track_id })),
});

test("a tracked object is one entry, with its best score and class", () => {
  const list = new Sightings();
  list.add(seen(10, ["car", 0.6, 7]));
  list.add(seen(11, ["truck", 0.9, 7]));
  list.add(seen(20, ["car", 0.5, 7]));
  const [entry, ...others] = list.rows();
  assert.equal(others.length, 0);
  assert.deepEqual([entry.class, entry.score, entry.first, entry.last], ["truck", 0.9, 10, 20]);
});

test("without a tracker a class is one entry until it has been gone for a moment", () => {
  const list = new Sightings();
  list.add(seen(10, ["person", 0.6], ["person", 0.7]));
  list.add(seen(11, ["person", 0.8]));
  list.add(seen(20, ["person", 0.5]));
  assert.deepEqual(list.rows().map((r) => [r.first, r.count, r.score]), [[20, 1, 0.5], [10, 2, 0.8]]);
});

test("cameras do not share objects", () => {
  const list = new Sightings();
  list.add(seen(10, ["car", 0.6, 7]));
  list.add({ ...seen(10, ["car", 0.6, 7]), camera_id: 2 });
  assert.equal(list.size, 2);
  assert.equal(list.rows({ camera: 2 }).length, 1);
});

test("the list is bounded and drops the oldest", () => {
  const list = new Sightings(3);
  for (let i = 1; i <= 5000; i += 1) list.add(seen(i, ["car", 0.5, i]));
  assert.deepEqual(list.rows().map((r) => r.track), [5000, 4999, 4998]);
  assert.equal(list.dropped, 4997);
});

test("an object that stays in view keeps its place and its start", () => {
  const list = new Sightings(3);
  for (let i = 1; i <= 50; i += 1) list.add(seen(i, ["person", 0.5, 1000], ["dog", 0.5, i]));
  const stays = list.rows().find((r) => r.track === 1000);
  assert.deepEqual([stays.first, stays.last, list.size], [1, 50, 3]);
});

test("a track number of an earlier run is another object", () => {
  const list = new Sightings();
  list.add(seen(10, ["car", 0.6, 1]), 1000);
  list.newRun();
  list.add(seen(12, ["bus", 0.6, 1]), 1100);
  assert.deepEqual(list.rows({ now: 1200 }).map((r) => [r.class, r.inView]), [["bus", true], ["car", false]]);
});

test("nothing is in view without fresh events", () => {
  const list = new Sightings();
  list.add(seen(10, ["car", 0.6, 1]), 1000);
  assert.equal(list.rows({ now: 1500 })[0].inView, true);
  assert.equal(list.rows({ now: 1500, live: false })[0].inView, false);
  assert.equal(list.rows({ now: 9000 })[0].inView, false);
});

test("when frames are skipped, objects stay in view until the next check", () => {
  const list = new Sightings();
  list.skipsFrames = true;
  list.add(seen(0, ["person", 0.6], ["dog", 0.6]), 0);
  list.add(seen(12, ["person", 0.6], ["dog", 0.6]), 12000);
  list.add(seen(24, ["person", 0.6]), 24000);
  const view = (now) => list.rows({ now }).map((r) => [r.class, r.first, r.inView]);
  assert.deepEqual(view(35000), [["dog", 0, false], ["person", 0, true]]);
  assert.deepEqual(view(43000), [["dog", 0, false], ["person", 0, false]]);
  list.add(seen(36, ["dog", 0.6]), 36000); // missing in the check before
  assert.equal(list.rows().filter((r) => r.class === "dog").length, 2);
});

test("filters by class and by score", () => {
  const list = new Sightings();
  list.add(seen(10, ["car", 0.8, 1], ["bus", 0.6, 2]));
  assert.deepEqual(list.rows({ min: 0.7 }).map((r) => r.track), [1]);
  assert.equal(list.rows({ min: 0.6 }).length, 2);
  assert.deepEqual(list.rows({ name: "bus" }).map((r) => r.track), [2]);
});

test("empty and malformed events are ignored", () => {
  const list = new Sightings();
  for (const event of [null, 5, {}, seen(1), { ts: 1, detections: [null, { class: 5, score: 1 }] }, { ts: "x", detections: [] }]) {
    assert.equal(list.add(event), false);
  }
  assert.equal(list.size, 0);
});
