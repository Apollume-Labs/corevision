import assert from "node:assert/strict";
import { test } from "node:test";

import { cameraHelp, cameraStatus, looksFor, modelStatus, pipelineActions, pipelineStatus, sortPipelines, systemHealth } from "../../app/dashboard/js/status.js";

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

test("a camera that is switched off is not called online or without signal", () => {
  assert.equal(cameraStatus({ enabled: false, status: "online" }).label, "Switched off");
  assert.equal(cameraStatus({ enabled: true, status: "offline" }).label, "No signal");
  assert.equal(cameraStatus({ enabled: true, status: "unknown" }).label, "Not checked yet");
});

test("nothing looks current while the API does not answer", () => {
  assert.equal(pipelineStatus("RUNNING", false).label, "Unknown");
  assert.equal(cameraStatus({ enabled: true, status: "online" }, false).label, "Unknown");
  assert.equal(cameraStatus({ enabled: true, status: "offline" }, false).label, "Unknown");
  assert.equal(modelStatus("available", false).label, "Unknown");
});

test("an offline camera says what is wrong and what to check", () => {
  const checks = {
    "The camera did not answer within 5 seconds.": /power/,
    "cannot connect": /power/,
    "The camera refused the user name or password.": /address of the camera/,
    "The camera answered, but has no stream at this path.": /last part of the address/,
    "no video received": /Restart/,
    "The connection was refused.": /port/,
    "the model does not answer": /Triton/,
    "the video decoder stopped, start the pipeline again": /start it again/,
    "the video cannot be decoded": /network.*H\.264/,
  };
  for (const [reason, check] of Object.entries(checks)) assert.match(cameraHelp(reason).check, check, reason);
  assert.equal(cameraHelp("The secure connection (TLS) failed.").wrong, "The secure connection (TLS) failed.");
  assert.ok(cameraHelp(null).wrong);
  assert.equal(cameraHelp("cannot connect").keepsTrying, true);
  assert.equal(cameraHelp("the video decoder stopped, start the pipeline again").keepsTrying, false);
});

test("what a model looks for is only what the API says", () => {
  assert.equal(looksFor(undefined), null);
  assert.deepEqual(looksFor({ labels_file: null, classes: null }), { text: "80 everyday kinds of objects", all: null });
  assert.deepEqual(looksFor({ labels_file: "tools.txt", classes: null }), { text: "the objects named in tools.txt", all: null });
  assert.deepEqual(looksFor({ labels_file: "tools.txt", classes: ["saw", "drill"] }), { text: "saw, drill", all: null });
});

test("many names are cut short, and all of them stay available", () => {
  const names = (n) => Array.from({ length: n }, (_, i) => `n${i + 1}`);
  assert.deepEqual(looksFor({ classes: names(80) }), { text: "n1, n2, n3, n4, n5, n6 and 74 more", all: names(80) });
  assert.equal(looksFor({ classes: names(8) }).text, "n1, n2, n3, n4, n5, n6 and 2 more");
  assert.equal(looksFor({ classes: names(7) }).all, null);
});

test("a model that is not available has a reason", () => {
  assert.equal(modelStatus("available").reason, null);
  assert.match(modelStatus("missing").reason, /does not have/);
  assert.match(modelStatus("error").reason, /does not answer/);
});

test("a part that does not work says what to do next", () => {
  const down = systemHealth({ ready: { database: "unavailable", triton: "unavailable", runtime: "unavailable" }, reachable: true });
  const gone = systemHealth({ reachable: false }).slice(0, 1);
  const noDatabase = systemHealth({ error: { code: "database_unavailable" }, reachable: true }).slice(1, 2);
  const notes = [...down.slice(1), ...gone, ...noDatabase].map((item) => item.note);
  assert.equal(notes.length, 5);
  for (const note of notes) assert.match(note, /Restart CoreVision if this stays for more than 2 minutes\.$/);
  for (const item of down.slice(2)) assert.match(item.note, /NVIDIA graphics card .* --profile gpu/);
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
  const down = { database: "available", triton: "available", runtime: "unavailable" };
  assert.deepEqual(labels({ ready: down, reachable: true }), ["Working", "Working", "Working", "Not answering"]);
  const ready = { database: "available", triton: "unavailable" };
  assert.deepEqual(labels({ ready, reachable: true }), ["Working", "Working", "Not answering", "Unknown"]);
});
