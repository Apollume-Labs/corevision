import assert from "node:assert/strict";
import { test } from "node:test";

import { Runs } from "../../app/dashboard/js/runs.js";
import { Sightings } from "../../app/dashboard/js/sightings.js";

const starting = { state: "STARTING", started_at: null };
const running = (at) => ({ state: "RUNNING", started_at: at });
const follow = (...states) => {
  const runs = new Runs();
  return states.map((state) => (state === "4001" ? runs.begin() : runs.update(state)));
};

test("a run is new when it starts, not again when it runs", () => {
  assert.deepEqual(follow(running("a"), starting, starting, running("b"), running("b")), [false, true, false, false, false]);
});

test("a restart that was too quick to be seen starting is noticed by its time", () => {
  assert.deepEqual(follow(running("a"), running("b")), [false, true]);
  assert.deepEqual(follow(running("a"), { state: "STOPPED" }, running("b")), [false, false, true]);
});

test("a run that the connection told about is not new again", () => {
  assert.deepEqual(follow(running("a"), "4001", running("a"), starting, running("b")), [false, undefined, false, false, false]);
});

test("the same track number before and after a restart is two objects", () => {
  const runs = new Runs();
  const list = new Sightings();
  const event = (ts, name) => ({ camera_id: 1, ts, detections: [{ class: name, score: 0.6, track_id: 1 }] });
  runs.update(running("a"));
  list.add(event(10, "person"));
  if (runs.update(starting)) list.newRun();
  list.add(event(15, "dog")); // before any answer says that it runs
  if (runs.update(running("b"))) list.newRun();
  list.add(event(16, "dog"));
  assert.deepEqual(list.rows().map((r) => [r.class, r.first, r.last]), [["dog", 15, 16], ["person", 10, 10]]);
});
