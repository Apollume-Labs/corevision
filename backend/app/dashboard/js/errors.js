// Turn API errors into something a person can act on.

export class ApiError extends Error {
  constructor(status, code, message, details = {}) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = details && typeof details === "object" ? details : {};
  }
}

// `network` errors never reached the API.
export const networkError = () =>
  new ApiError(0, "network", "Nightglass does not answer. Check that it is running, then try again.");

const LABELS = {
  name: "Name",
  rtsp_url: "Address",
  tags: "Tags",
  enabled: "Switched on",
  camera_ids: "Cameras",
  model_id: "Model",
  threshold: "How sure",
  batch_size: "Batch size",
  infer_interval: "Pictures to skip",
  output_rtsp_port: "Preview port",
  width: "Picture width",
  height: "Picture height",
  triton_model_name: "Model in Triton",
  triton_model_version: "Version",
  labels_file: "Labels file",
  input_shape: "Input size",
  parser_type: "Output format",
};

const FIELD_OF_CODE = {
  name_taken: "name",
  masked_password: "rtsp_url",
  port_taken: "output_rtsp_port",
  no_free_port: "output_rtsp_port",
  camera_not_found: "camera_ids",
  triton_model_not_found: "triton_model_name",
  triton_model_error: "triton_model_name",
};

const IN_WORDS = {
  masked_password:
    "Type the real password in place of ***. The saved one is only kept while user, host and port stay the same.",
  runtime_unavailable: null,
};

const STATE_CONFLICT = {
  CREATED: "This pipeline has not been started yet.",
  STARTING: "This pipeline is starting already.",
  RUNNING: "This pipeline is running already.",
  STOPPING: "This pipeline is still stopping. Try again in a moment.",
  STOPPED: "This pipeline has stopped already.",
  ERROR: "This pipeline has already ended with an error.",
};

export const CHOOSE_CAMERA = "Choose at least one camera.";

export function fieldMessage(field, message) {
  if (field === "camera_ids" && /at least 1 item/.test(message)) return CHOOSE_CAMERA;
  const label = LABELS[field.split(".")[0]] ?? field;
  const text = String(message)
    .replace(/^(Input|String|List|Value) should /, "must ")
    .replace(/^must match pattern .*$/, "contains characters that are not allowed here")
    .replace(/^Field required$/, "is needed")
    .replace("greater than or equal to", "at least")
    .replace("less than or equal to", "at most")
    .replace(/^must have at least 1 character$/, "is needed");
  const sentence = /^(must|is|contains)\b/.test(text) ? `${label} ${text}` : text;
  return /[.!?]$/.test(sentence) ? sentence : `${sentence}.`;
}

// { message, links: [{ id, name }], fields: { field: message } }
export function describe(error) {
  if (!(error instanceof ApiError)) {
    return { message: "Something went wrong on this page. Reload it and try again.", links: [], fields: {} };
  }
  const { code, details } = error;
  const fields = {};
  if (code === "validation_error" && Array.isArray(details.fields)) {
    for (const { field, message } of details.fields) {
      const name = String(field).split(".")[0];
      fields[name] ??= fieldMessage(name, message);
    }
  }
  let message = IN_WORDS[code] ?? error.message;
  if (code === "invalid_state" && STATE_CONFLICT[details.state]) message = STATE_CONFLICT[details.state];
  if (FIELD_OF_CODE[code]) fields[FIELD_OF_CODE[code]] = message;
  const links = Array.isArray(details.pipelines)
    ? details.pipelines.filter((p) => Number.isInteger(p?.id)).map((p) => ({ id: p.id, name: String(p.name) }))
    : [];
  return { message, links, fields };
}
