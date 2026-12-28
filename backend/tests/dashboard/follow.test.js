import assert from "node:assert/strict";
import { test } from "node:test";

import { around, at, next, pick } from "../../app/dashboard/js/follow.js";

const box = (track_id, score, xyxy) => ({ class: "box", track_id, score, xyxy });
const all = [box(1, 0.7, [500, 0, 600, 100]), box(2, 0.9, [0, 0, 400, 400]), box(3, 0.6, [100, 100, 200, 200])];

test("the surest object is shown, and it stays while it is in view", () => {
  assert.equal(pick(all).track_id, 2);
  assert.equal(pick(all, { before: 1 }).track_id, 1);
  assert.equal(pick(all, { before: 8 }).track_id, 2);
  assert.equal(pick(all, { before: 3, min: 0.65 }).track_id, 2, "the one from before is hidden now");
  assert.equal(pick(all, { min: 0.95 }), null);
  assert.equal(pick([]), null);
});

test("a followed object is shown also when it is less sure, and no other one in its place", () => {
  assert.equal(pick(all, { followed: 3, min: 0.65 }).track_id, 3);
  assert.equal(pick(all, { followed: 8 }), null);
});

test("a click takes the smallest object at that place", () => {
  assert.equal(at(all, 150, 150).track_id, 3);
  assert.equal(at(all, 150, 150, 0.65).track_id, 2);
  assert.equal(at(all, 450, 50), null);
});

test("next goes from left to right and begins again", () => {
  assert.deepEqual([null, 2, 3, 1].map((track) => next(all, track).track_id), [2, 3, 1, 2]);
  assert.equal(next([box(null, 0.9, [0, 0, 1, 1])], null), null, "an object without a number cannot be followed");
});

test("objects that make no sense are left out", () => {
  const odd = [box(1, 0.9, null), box(2, 0.9, [0, 0, "a", 1]), box(3, NaN, [0, 0, 1, 1]), null];
  assert.equal(pick(odd), null);
  assert.equal(at(odd, 0, 0), null);
  assert.equal(next(odd, null), null);
});

test("the square around an object stays inside the picture", () => {
  const middle = around([600, 300, 700, 400], 1280, 720);
  assert.ok(Math.abs(middle.width * 1280 - 135) < 1e-9 && Math.abs(middle.height * 720 - 135) < 1e-9);
  const edge = around([0, 0, 100, 100], 1280, 720);
  assert.deepEqual([edge.left, edge.top], [0, 0]);
  const huge = around([0, 0, 1280, 720], 1280, 720);
  assert.equal(huge.height, 1);
  assert.ok(huge.left > 0 && huge.left + huge.width < 1);
});
