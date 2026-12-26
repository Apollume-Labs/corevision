import assert from "node:assert/strict";
import { test } from "node:test";

import { silentAfter } from "../../app/dashboard/js/silence.js";

test("a camera whose frames are all checked is silent after 4 s", () => {
  assert.equal(silentAfter(0, 25), 4000);
  assert.equal(silentAfter(4, 25), 4000);
});

test("skipped frames and a low frame rate give it more time", () => {
  assert.equal(silentAfter(300, 25), 36120); // an event every 12 s
  assert.equal(silentAfter(49, 5), 30000);
  assert.equal(silentAfter(0, 0.5), 6000);
});

test("without a known frame rate, skipped frames are not called silence", () => {
  assert.equal(silentAfter(300, null), Infinity);
  assert.equal(silentAfter(300, undefined), Infinity);
  assert.equal(silentAfter(0, null), 4000);
});

test("no frames at all are silence, however many are skipped", () => {
  assert.equal(silentAfter(300, 0), 4000);
});

test("it is never less than 4 s", () => {
  for (const interval of [0, 1, 30, 300]) {
    for (const fps of [null, 0, 0.1, 1, 25, 1000]) assert.ok(silentAfter(interval, fps) >= 4000);
  }
});
