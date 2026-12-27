import assert from "node:assert/strict";
import { test } from "node:test";

import { Beginnings, cameraNow } from "../../app/dashboard/js/camera-now.js";
import { ago } from "../../app/dashboard/js/format.js";
import { cameraStatus } from "../../app/dashboard/js/status.js";

const START = Date.parse("2026-12-27T04:00:00Z");
const at = (seconds) => new Date(START + seconds * 1000).toISOString();
const run = (more = {}) => ({ id: 1, state: "RUNNING", started_at: at(0), camera_ids: [7], ...more });
const camera = (more = {}) => ({ id: 7, enabled: true, status: "offline", status_reason: "no video received", checked_at: at(0), ...more });
const look = (more, { pipelines = [run()], beginning = true, heard = false } = {}) => cameraNow(camera(more), pipelines, { isBeginning: () => beginning, hasSent: () => heard });

test("a camera without video yet is connecting, only at the beginning of a run", () => {
  assert.equal(look().status, "connecting");
  assert.deepEqual(cameraStatus(look()), { tone: "busy", label: "Connecting" });
  assert.equal(look({}, { beginning: false }).status, "offline");
  assert.equal(cameraStatus(look({}, { beginning: false })).label, "No signal");
  assert.equal(look({}, { heard: true }).status, "online", "its events are newer than the list");
});

test("a real reason is said at once", () => {
  for (const status_reason of ["wrong user name or password", "stream not found", null]) {
    assert.equal(look({ status_reason }).status, "offline", String(status_reason));
  }
});

test("a run is at its beginning for ten seconds", () => {
  const runs = new Beginnings();
  runs.update([run({ state: "STARTING", started_at: null })], START - 3000);
  assert.equal(runs.has(1, START), false);
  runs.update([run()], START + 1000);
  assert.equal(runs.has(1, START + 10900), true);
  assert.equal(runs.has(1, START + 11000), false);
  runs.update([run({ started_at: at(60) })], START + 61000);
  assert.equal(runs.has(1, START + 62000), true, "a restart");
  runs.update([run({ state: "STOPPED" })], START + 63000);
  assert.equal(runs.has(1, START + 63000), false);
});

test("a page that is opened later counts from the start of the run", () => {
  const opened = (seconds) => {
    const runs = new Beginnings();
    runs.update([run()], START + seconds * 1000);
    return runs.has(1, START + seconds * 1000);
  };
  assert.equal(opened(4), true);
  assert.equal(opened(60), false);
  assert.equal(opened(-3600), false, "the clock of this computer is wrong");
});

test("without a running pipeline a state is only that of the last check", () => {
  const now = START + 45 * 60000;
  for (const pipelines of [[], [run({ state: "STOPPED" })], [run({ camera_ids: [8] })]]) {
    const online = look({ status: "online", status_reason: null }, { pipelines });
    assert.deepEqual(cameraStatus(online, true, now), { tone: "idle old", label: "Online when last checked, 45 minutes ago" });
  }
  assert.deepEqual(cameraStatus(look({}, { pipelines: [] }), true, now), { tone: "bad old", label: "No signal when last checked, 45 minutes ago" });
  assert.deepEqual(cameraStatus(look({ status: "online" }), true, now), { tone: "ok", label: "Online" });
  assert.equal(cameraStatus(look({ status: "online", enabled: false }, { pipelines: [] }), true, now).label, "Switched off");
  assert.equal(cameraStatus(look({ status: "online" }, { pipelines: [] }), false, now).label, "Unknown");
});

test("how long ago is said in words", () => {
  const said = (seconds) => ago(at(0), START + seconds * 1000);
  assert.equal(said(20), "less than a minute ago");
  assert.equal(said(60), "1 minute ago");
  assert.equal(said(3599), "59 minutes ago");
  assert.equal(said(3600), "1 hour ago");
  assert.equal(said(47 * 3600), "47 hours ago");
  assert.equal(said(72 * 3600), "3 days ago");
  assert.equal(said(-5), "less than a minute ago");
  assert.match(said(-600), /^today at|2026$/, "not a guess when the clocks differ");
  assert.equal(ago(null), null);
});
