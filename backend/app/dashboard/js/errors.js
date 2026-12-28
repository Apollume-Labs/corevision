// Turn API errors into something a person can act on.

export class ApiError extends Error {
  constructor(status, code, message, details = {}) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.at = Date.now();
    this.details = details && typeof details === "object" ? details : {};
  }
}

// `network` errors never reached the API.
export const networkError = () =>
  new ApiError(0, "network", "CoreVision does not answer. Check that it is running, then try again.");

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
  triton_model_name: "Folder",
  triton_model_version: "Version",
  labels_file: "Names file",
  input_shape: "Picture size",
  parser_type: "Output format",
  code: "Setup code",
  password: "Password",
  old_password: "Password of now",
  new_password: "New password",
  scope: "What it can do",
  days: "Days until it ends",
};

const FIELD_OF_CODE = {
  name_taken: "name",
  masked_password: "rtsp_url",
  wrong_setup_code: "code",
  weak_password: "password",
  port_taken: "output_rtsp_port",
  no_free_port: "output_rtsp_port",
  camera_not_found: "camera_ids",
  triton_model_not_found: "triton_model_name",
  triton_model_error: "triton_model_name",
  classes_do_not_match: "labels_file",
};

const IN_WORDS = {
  masked_password:
    "Type the real password in place of ***. The saved one is only kept while user, host and port stay the same.",
};

// Why a pipeline failed, as the video runtime says it, and what a person can do about it.
const FAILURES = [
  [/^Triton could not run/, "The detection does not work. Open System and look at Detection. Then press Try again."],
  [/^Triton stopped answering/, "The detection does not answer any more. Open System and look at Detection. Then press Try again."],
  [/^The video runtime cannot be reached/, "The video part of CoreVision does not answer. Open System. When Video says Working, press Try again."],
  [/^The video runtime was (stopped|restarted)/, "The video part of CoreVision was stopped or restarted. Press Try again."],
  [/^No video within/, "No camera sent video. Open Cameras and press Check again."],
];

// The API calls it a pipeline, the pages call it a scenario.
const inPageWords = (text) => text.replace(/\b([Pp])ipeline(s?)\b/g, (_, p, many) => `${p === "P" ? "S" : "s"}cenario${many}`);

// { message, details }: `details` is the original for a report, with the names of the cameras, or null
// when the message is the original.
export function explain(original, cameras = []) {
  const known = FAILURES.find(([pattern]) => pattern.test(original));
  if (!known) return { message: inPageWords(original), details: null };
  const details = original.replace(/\bcamera (\d+)(?=:)/g, (text, id) => {
    const camera = cameras.find((c) => c.id === Number(id));
    return camera ? `${camera.name} (${text})` : text;
  });
  return { message: known[1], details };
}

const STATE_CONFLICT = {
  CREATED: "This scenario has not been started yet.",
  STARTING: "This scenario is starting already.",
  RUNNING: "This scenario is running already.",
  STOPPING: "This scenario is still stopping. Try again in a moment.",
  STOPPED: "This scenario has stopped already.",
  ERROR: "This scenario has already ended with an error.",
};

export const CHOOSE_CAMERA = "Choose at least one camera.";

const ADDRESS = [
  [
    /must not contain spaces or special characters/,
    "The address has a space or a special character. In the password write a space as %20, # as %23, @ as %40, / as %2F.",
  ],
  [/must (have a valid host|contain a host|have a port)/, "The address is not complete. If the password has # or /, write %23 or %2F."],
];

export function fieldMessage(field, message) {
  if (field === "camera_ids" && /at least 1 item/.test(message)) return CHOOSE_CAMERA;
  const address = field === "rtsp_url" && ADDRESS.find(([pattern]) => pattern.test(message));
  if (address) return address[1];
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

// { message, details, links: [{ href, name }], fields: { field: message } }, `details` as in explain
export function describe(error) {
  if (!(error instanceof ApiError)) {
    return { message: "Something went wrong on this page. Reload it and try again.", details: String(error), links: [], fields: {} };
  }
  const { code, details } = error;
  const fields = {};
  if (code === "validation_error" && Array.isArray(details.fields)) {
    for (const { field, message } of details.fields) {
      const name = String(field).split(".")[0];
      fields[name] ??= fieldMessage(name, message);
    }
  }
  const explained = explain(String(error.message));
  let message = IN_WORDS[code] ?? explained.message;
  if (code === "invalid_state" && STATE_CONFLICT[details.state]) message = STATE_CONFLICT[details.state];
  if (FIELD_OF_CODE[code]) fields[FIELD_OF_CODE[code]] = message;
  const list = (value) => (Array.isArray(value) ? value : []);
  const links = [
    ...list(details.pipelines).filter((p) => Number.isInteger(p?.id)).map((p) => ({ href: `#/pipelines/${p.id}`, name: String(p.name) })),
    // From extensions, to their pages.
    ...list(details.links).filter((l) => String(l?.address).startsWith("/")).map((l) => ({ href: `#${l.address}`, name: String(l.name) })),
  ];
  return { message, details: message === explained.message ? explained.details : null, links, fields };
}
