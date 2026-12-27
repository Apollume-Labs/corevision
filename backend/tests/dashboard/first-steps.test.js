import assert from "node:assert/strict";
import { test } from "node:test";

import { nextStep } from "../../app/dashboard/js/first-steps.js";

test("after the first camera comes a model, then a pipeline, then nothing", () => {
  const cameras = [{ id: 1 }];
  const models = [{ id: 2 }];
  assert.equal(nextStep({ cameras: [], models: [], pipelines: [] }), null);
  assert.equal(nextStep({ cameras, models: null, pipelines: [] }), null, "the models are not known yet");
  assert.equal(nextStep({ cameras, models: [], pipelines: [] }).text, "add a model");
  assert.equal(nextStep({ cameras, models, pipelines: [] }).text, "create a pipeline");
  assert.equal(nextStep({ cameras, models, pipelines: [{ id: 3 }] }), null);
});
