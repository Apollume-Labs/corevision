import assert from "node:assert/strict";
import { test } from "node:test";

import { measures } from "../../app/dashboard/js/measures.js";

const values = (now) => measures(now).map(([, value]) => value);

test("measurements in words", () => {
  const now = { fps_per_camera: { 1: 25, 2: 24.5 }, avg_inference_latency_ms: 21.4, frames_dropped: 0, pipeline_uptime_seconds: 75 };
  assert.deepEqual(values(now), ["1 min 15 s", "49.5", "21 ms", "0"]);
});

test("dashes when nothing is known now", () => {
  assert.deepEqual(values(null), ["–", "–", "–", "–"]);
  assert.deepEqual(values({ fps_per_camera: null, last_error: null }), ["–", "–", "–", "–"]);
});
