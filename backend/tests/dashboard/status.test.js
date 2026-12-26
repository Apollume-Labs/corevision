import assert from "node:assert/strict";
import { test } from "node:test";

import { cameraStatus, modelStatus, pipelineActions, pipelineStatus, sortPipelines, systemHealth } from "../../app/dashboard/js/status.js";

const labels = (health) => systemHealth(health).map((item) => item.label);
const allowed = (state, missing = []) =>
  Object.entries(pipelineActions({ state, missing }))
    .filter(([, yes]) => yes)
    .map(([name]) => name);

test("only actions that the API accepts are offered", () => {
  assert.deepEqual(allowed("CREATED"), ["start", "edit", "remove"]);
  assert.deepEqual(allowed("STARTING"), ["stop"]);
  assert.deepEqual(allowed("RUNNING"), ["stop", "restart"]);
  assert.deepEqual(allowed("STOPPING"), []);
  assert.deepEqual(allowed("STOPPED"), ["start", "edit", "remove"]);
  assert.deepEqual(allowed("ERROR"), ["start", "edit", "remove"]);
});

test("a pipeline with something missing cannot start, but can be repaired", () => {
  assert.deepEqual(allowed("STOPPED", ["camera 'a'"]), ["edit", "remove"]);
});

test("a state this page does not know offers no start and does not break it", () => {
  assert.equal(pipelineStatus("PAUSED").label, "Unknown state");
  assert.equal(pipelineActions({ state: "PAUSED" }).start, false);
});

test("running pipelines come first, then failed ones", () => {
  const list = [
    { name: "d", state: "STOPPED" },
    { name: "c", state: "ERROR" },
    { name: "b", state: "RUNNING" },
    { name: "a", state: "RUNNING" },
  ];
  assert.deepEqual(sortPipelines(list).map((p) => p.name), ["a", "b", "c", "d"]);
});

test("a disabled camera is not called online or offline", () => {
  assert.equal(cameraStatus({ enabled: false, status: "online" }).label, "Disabled");
  assert.equal(cameraStatus({ enabled: true, status: "offline", status_reason: "why" }).reason, "why");
  assert.equal(cameraStatus({ enabled: true, status: "unknown" }).label, "Not checked");
});

test("a model that is not available has a reason", () => {
  assert.equal(modelStatus("available").reason, null);
  assert.match(modelStatus("missing").reason, /does not have/);
  assert.match(modelStatus("error").reason, /does not answer/);
});

test("health says nothing before the first answer", () => {
  assert.deepEqual(labels({}), Array(4).fill("Checking"));
});

test("without the API the rest is unknown, whatever was known before", () => {
  const ready = { database: "available", triton: "available", runtime: "available" };
  assert.deepEqual(labels({ ready, reachable: false }), ["Not answering", "Unknown", "Unknown", "Unknown"]);
});

test("a stopped database is told apart from a stopped API", () => {
  const error = { code: "database_unavailable" };
  assert.deepEqual(labels({ error, reachable: true }), ["Working", "Not answering", "Unknown", "Unknown"]);
});

test("each part has its own state, and one that is not reported is unknown", () => {
  const ready = { database: "available", triton: "unavailable" };
  assert.deepEqual(labels({ ready, reachable: true }), ["Working", "Working", "Not answering", "Unknown"]);
});
