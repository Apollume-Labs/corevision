import assert from "node:assert/strict";
import { test } from "node:test";

import { ApiError, describe } from "../../app/dashboard/js/errors.js";

test("a refused delete names the pipelines in the way", () => {
  const pipelines = [{ id: 3, name: "Street" }, { id: "x", name: "bad" }];
  const { message, links } = describe(new ApiError(409, "camera_in_use", "In use.", { pipelines }));
  assert.equal(message, "In use.");
  assert.deepEqual(links, [{ id: 3, name: "Street" }]);
});

test("validation errors go to their fields, in words", () => {
  const fields = [
    { field: "rtsp_url", message: "must start with rtsp:// or rtsps://" },
    { field: "camera_ids", message: "List should have at least 1 item after validation, not 0" },
    { field: "threshold", message: "Input should be less than or equal to 1" },
    { field: "camera_ids.0", message: "second error of a field" },
  ];
  assert.deepEqual(describe(new ApiError(422, "validation_error", "x", { fields })).fields, {
    rtsp_url: "Address must start with rtsp:// or rtsps://.",
    camera_ids: "Cameras must have at least 1 item after validation, not 0.",
    threshold: "Minimum score must be at most 1.",
  });
});

test("a taken name or port is shown at its field", () => {
  assert.deepEqual(Object.keys(describe(new ApiError(409, "name_taken", "Taken.")).fields), ["name"]);
  assert.deepEqual(Object.keys(describe(new ApiError(409, "port_taken", "Taken.")).fields), ["output_rtsp_port"]);
});

test("a state conflict says what the pipeline does now", () => {
  const error = new ApiError(409, "invalid_state", "Pipeline 'a' is RUNNING.", { state: "RUNNING" });
  assert.equal(describe(error).message, "This pipeline is running already.");
});

test("odd details and unexpected errors do not break the message", () => {
  assert.equal(describe(new ApiError(500, "unknown", "Oops.", null)).message, "Oops.");
  assert.match(describe(new TypeError("secret")).message, /^Something went wrong/);
});
