import assert from "node:assert/strict";
import { test } from "node:test";

import { ApiError, describe, explain } from "../../app/dashboard/js/errors.js";

test("a refused delete names the pipelines in the way", () => {
  const pipelines = [{ id: 3, name: "Front" }, { id: "x", name: "bad" }];
  const { message, links } = describe(new ApiError(409, "camera_in_use", "In use.", { pipelines }));
  assert.equal(message, "In use.");
  assert.deepEqual(links, [{ href: "#/pipelines/3", name: "Front" }]);
});

test("an extension can name its own pages that are in the way", () => {
  const links = [{ name: "Front door", address: "/notes/3" }, { name: "Elsewhere", address: "https://example.com" }, null];
  assert.deepEqual(describe(new ApiError(409, "camera_has_notes", "x", { links })).links, [{ href: "#/notes/3", name: "Front door" }]);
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
    camera_ids: "Choose at least one camera.",
    threshold: "How sure must be at most 1.",
  });
});

test("an address that is refused says what to write instead", () => {
  const said = (message) => describe(new ApiError(422, "validation_error", "x", { fields: [{ field: "rtsp_url", message }] })).fields.rtsp_url;
  assert.match(said("must not contain spaces or special characters; percent-encode them"), /^The address has a space .* # as %23/);
  for (const message of ["must have a valid host and a port from 1 to 65535", "must contain a host", "must have a port from 1 to 65535"]) {
    assert.match(said(message), /^The address is not complete\. .*%23 or %2F\.$/);
  }
});

test("a masked password is shown at the address", () => {
  const { fields } = describe(new ApiError(422, "masked_password", "The password in rtsp_url is masked."));
  assert.match(fields.rtsp_url, /^Type the real password/);
});

test("a failed pipeline says what to do, and keeps the original for a report", () => {
  const original = "No video within 30 s (camera 3: cannot connect, camera 9: no video received).";
  assert.deepEqual(explain(original, [{ id: 3, name: "Workshop" }]), {
    message: "No camera sent video. Open Cameras and press Check again.",
    details: "No video within 30 s (Workshop (camera 3): cannot connect, camera 9: no video received).",
  });
  for (const text of ["Triton could not run the model 'a' (x).", "Triton stopped answering for the model 'a'.", "The video runtime cannot be reached."]) {
    const { message, details } = explain(text);
    assert.match(message, /Open System.*press Try again\.$/);
    assert.equal(details, text);
    // It is also said when the detection stopped while the pipeline was running.
    assert.equal(/did not start/.test(message), false);
  }
  for (const original of ["The video runtime was stopped.", "The video runtime was restarted."]) {
    assert.deepEqual(explain(original), {
      message: "The video part of CoreVision was stopped or restarted. Press Try again.",
      details: original,
    });
  }
  assert.deepEqual(explain("The video stream ended."), { message: "The video stream ended.", details: null });
});

test("an API error keeps its original too", () => {
  const text = "The video runtime cannot be reached. It runs only with the Compose profile 'gpu'.";
  const { message, details } = describe(new ApiError(503, "runtime_unavailable", text));
  assert.match(message, /^The video part/);
  assert.equal(details, text);
  assert.equal(describe(new ApiError(409, "x", "In use.")).details, null);
});

test("a taken name or port is shown at its field", () => {
  assert.deepEqual(Object.keys(describe(new ApiError(409, "name_taken", "Taken.")).fields), ["name"]);
  assert.deepEqual(Object.keys(describe(new ApiError(409, "port_taken", "Taken.")).fields), ["output_rtsp_port"]);
});

test("a labels file of another model is said at the names file", () => {
  const error = new ApiError(422, "classes_do_not_match", "The model tells 3 classes apart, but the labels file has 80 names.");
  assert.deepEqual(Object.keys(describe(error).fields), ["labels_file"]);
});

test("a state conflict says what the pipeline does now", () => {
  const error = new ApiError(409, "invalid_state", "Pipeline 'a' is RUNNING.", { state: "RUNNING" });
  assert.equal(describe(error).message, "This scenario is running already.");
});

test("odd details and unexpected errors do not break the message", () => {
  assert.equal(describe(new ApiError(500, "unknown", "Oops.", null)).message, "Oops.");
  assert.match(describe(new TypeError("secret")).message, /^Something went wrong/);
});
