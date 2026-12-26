import assert from "node:assert/strict";
import { test } from "node:test";

import { createLists } from "../../app/dashboard/js/lists.js";

// An API whose answers are given by hand.
function setup() {
  const asked = [];
  const ask = (name) => () => new Promise((resolve, reject) => asked.push({ name, resolve, reject }));
  const shared = createLists({ pipelines: ask("pipelines"), cameras: ask("cameras"), models: ask("models") }, { now: () => 0 });
  return { ...shared, asked, answer: (name, value) => asked.splice(asked.findIndex((a) => a.name === name), 1)[0].resolve(value) };
}
const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

test("a slow answer does not bring a deleted model back", async () => {
  const { lists, readModels, drop, answer, asked } = setup();
  readModels({ force: true });
  answer("models", [{ id: 1 }, { id: 2 }]);
  await settle();
  const reading = readModels({ force: true });
  drop("models", 1);
  answer("models", [{ id: 1 }, { id: 2 }]);
  await settle();
  assert.deepEqual(lists.models, [{ id: 2 }]);
  assert.equal(asked.length, 1, "asked again at once");
  answer("models", [{ id: 2 }]);
  await reading;
  assert.deepEqual(lists.models, [{ id: 2 }]);
});

test("a slow answer does not undo a change to a camera", async () => {
  const { lists, read, put, answer } = setup();
  const give = (enabled) => (answer("pipelines", []), answer("cameras", [{ id: 1, enabled }]));
  read();
  give(true);
  await settle();
  const reading = read();
  put("cameras", { id: 1, enabled: false });
  give(true);
  await settle();
  assert.equal(lists.cameras[0].enabled, false);
  give(false);
  await reading;
  assert.equal(lists.cameras[0].enabled, false);
});

test("without an answer the last lists stay, another error replaces them", async () => {
  const { lists, read, answer, asked } = setup();
  read();
  answer("pipelines", []);
  answer("cameras", []);
  await settle();
  const fail = async (code) => {
    const reading = read();
    asked.splice(0).forEach((a) => a.reject({ code }));
    await reading;
  };
  await fail("network");
  assert.deepEqual([lists.pipelines, lists.error], [[], null]);
  await fail("database_unavailable");
  assert.deepEqual([lists.pipelines, lists.error.code], [null, "database_unavailable"]);
});
