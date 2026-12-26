import assert from "node:assert/strict";
import { test } from "node:test";

import { clock, duration, percent } from "../../app/dashboard/js/format.js";
import { poll } from "../../app/dashboard/js/poll.js";

const settle = () => new Promise((resolve) => setTimeout(resolve, 5));

function setup(task) {
  const doc = new EventTarget();
  doc.hidden = false;
  const timers = new Map();
  let next = 1;
  const p = poll(task, 1000, {
    doc,
    setTimer: (run) => (timers.set(next, run), next++),
    clearTimer: (id) => timers.delete(id),
  });
  const show = (visible) => {
    doc.hidden = !visible;
    doc.dispatchEvent(new Event("visibilitychange"));
  };
  return { p, timers, show };
}

test("the pause starts after the answer, and an error does not end it", async () => {
  let finish;
  let runs = 0;
  const { p, timers } = setup(() => {
    runs += 1;
    return new Promise((_, fail) => (finish = fail));
  });
  assert.deepEqual([runs, timers.size], [1, 0]);
  finish(new Error("no"));
  await settle();
  assert.equal(timers.size, 1);
  p.stop();
  assert.equal(timers.size, 0);
});

test("a hidden page asks nothing, and asks at once when it is seen again", async () => {
  let runs = 0;
  const { p, timers, show } = setup(async () => {
    runs += 1;
  });
  await settle();
  show(false);
  assert.equal(timers.size, 0);
  show(true);
  await settle();
  assert.equal(runs, 2);
  p.stop();
  show(true);
  assert.equal(runs, 2);
});

test("asking during a request asks once more afterwards", async () => {
  let runs = 0;
  const { p } = setup(async () => {
    runs += 1;
    await settle();
  });
  p.now();
  p.now();
  await settle();
  await settle();
  await settle();
  assert.equal(runs, 2);
  p.stop();
});

test("numbers and times", () => {
  assert.deepEqual([0, 61, 3661, 200000, NaN].map(duration), ["0 s", "1 min 01 s", "1 h 01 min", "2 days 7 h", "–"]);
  assert.equal(percent(0.916), "92 %");
  assert.equal(clock(NaN), "–");
});
