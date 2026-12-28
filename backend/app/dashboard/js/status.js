import { ago } from "./format.js";

// What the API says, in words for a person. `tone` is ok, busy, bad or idle.

export const ACTIVE = new Set(["STARTING", "RUNNING", "STOPPING"]);

const PIPELINE = {
  CREATED: ["idle", "Not started"],
  STARTING: ["busy", "Starting"],
  RUNNING: ["ok", "Running"],
  STOPPING: ["busy", "Stopping"],
  STOPPED: ["idle", "Stopped"],
  ERROR: ["bad", "Failed"],
};

// `current` is false while the API does not answer: then nobody knows what is going on.
const UNKNOWN = { tone: "idle", label: "Unknown" };

export function pipelineStatus(state, current = true) {
  if (!current) return UNKNOWN;
  const [tone, label] = PIPELINE[state] ?? ["idle", "Unknown state"];
  return { tone, label };
}

// The same rules as the API, so that a button that would be refused is not offered.
export function pipelineActions({ state, missing = [] }) {
  const active = ACTIVE.has(state);
  const complete = missing.length === 0;
  return {
    start: !active && state in PIPELINE && complete,
    stop: state === "STARTING" || state === "RUNNING",
    restart: state === "RUNNING" && complete,
    edit: !active,
    remove: !active,
  };
}

// Running first, then failed ones, then the rest, each in order of name.
const ORDER = { RUNNING: 0, STARTING: 1, STOPPING: 2, ERROR: 3 };
export function sortPipelines(pipelines) {
  const place = (p) => ORDER[p.state] ?? 4;
  return [...pipelines].sort((a, b) => place(a) - place(b) || a.name.localeCompare(b.name));
}

// A camera from cameraNow that no running pipeline uses has only the state of its last check.
export function cameraStatus(camera, current = true, now = Date.now()) {
  if (!camera.enabled) return { tone: "idle", label: "Switched off" };
  if (!current) return UNKNOWN;
  if (camera.status === "connecting") return { tone: "busy", label: "Connecting" };
  const old = camera.watched === false;
  const when = old ? [" when last checked", ago(camera.checked_at, now)].filter(Boolean).join(", ") : "";
  if (camera.status === "online") return { tone: old ? "idle old" : "ok", label: `Online${when}` };
  if (camera.status === "offline") return { tone: old ? "bad old" : "bad", label: `No signal${when}` };
  return { tone: "idle", label: "Not checked yet" };
}

const CHECK_POWER = "Check that the camera has power and is connected to the network.";
const CHECK_ADDRESS = "Check the address of the camera.";
const CAMERA_HELP = [
  [/did not answer|cannot connect|connection failed/i, "It does not answer.", CHECK_POWER],
  [/refused the user name|wrong user name/i, "It refuses the user name or password.", "Check both in the address of the camera."],
  [/stream not found|no stream at this path/i, "It answers, but not at this address.", "Check the last part of the address, after the host name."],
  [/no video received/i, "It answers, but sends no video.", "Restart the camera, then check again."],
  [/model does not answer/i, "The camera works, but the detection does not answer.", "Look at Detection (Triton) on the System page."],
  [/decoder stopped/i, "Its video cannot be read any more.", "Stop the pipeline, then start it again.", false],
  [/cannot be decoded/i, "Its video cannot be read.", "Check the network connection of the camera, and that it sends H.264 or H.265."],
  [/ended the stream/i, "It stopped sending video.", "Nightglass keeps trying. If it stays like this, restart the camera."],
  [/host name could not be found/i, "Its name is not known in your network.", CHECK_ADDRESS],
  [/connection was refused|not RTSP/i, "Something answers there, but not a camera stream.", "Check the address and its port. Cameras often use 554."],
];

// What is wrong with an offline camera, and what to look at. Unknown reasons are shown as they are.
export function cameraHelp(reason) {
  const known = CAMERA_HELP.find(([pattern]) => pattern.test(reason ?? ""));
  if (known) return { wrong: known[1], check: known[2], keepsTrying: known[3] ?? true };
  return { wrong: reason ?? "It sends no video.", check: `${CHECK_POWER} Then check its address.`, keepsTrying: true };
}

const FEW = 6;

// What a model can detect: `text` in a few words, and `all` names when the text leaves some out.
// Without the names, say only what is known: which file has them, or that they are the 80 of COCO.
export function looksFor(model) {
  if (!model) return null;
  const { classes, labels_file: file } = model;
  if (!Array.isArray(classes) || classes.length === 0) {
    return { text: file ? `the objects named in ${file}` : "80 everyday kinds of objects", all: null };
  }
  // Not "and 1 more": that name is as short.
  if (classes.length <= FEW + 1) return { text: classes.join(", "), all: null };
  return { text: `${classes.slice(0, FEW).join(", ")} and ${classes.length - FEW} more`, all: classes };
}

export function modelStatus(status, current = true) {
  if (!current) return { ...UNKNOWN, reason: null };
  if (status === "available") return { tone: "ok", label: "Ready", reason: null };
  if (status === "missing") {
    return { tone: "bad", label: "Missing", reason: "Triton does not have this model." };
  }
  return {
    tone: "bad",
    label: "Not ready",
    reason: "Triton does not answer, or it could not load this model.",
  };
}

const RESTART = "Restart Nightglass if this stays for more than 2 minutes.";
const NEEDS_GPU = "Detection needs an NVIDIA graphics card and the start with --profile gpu.";
const NO_DATABASE = `Cameras, models and pipelines cannot be read now. ${RESTART}`;

// `ready` is the answer of /health/ready, `error` what it failed with, `reachable` whether the API
// answers at all. Before the first answer both are empty.
export function systemHealth({ ready = null, error = null, reachable = null }) {
  const item = (name, tone, label, note = null) => ({ name, tone, label, note });
  const unknown = (name) => item(name, "idle", reachable === null ? "Checking" : "Unknown");
  if (reachable === false) {
    return [
      item("Nightglass", "bad", "Not answering", `Check that it is running. This page connects again by itself. ${RESTART}`),
      unknown("Database"),
      unknown("Detection (Triton)"),
      unknown("Video"),
    ];
  }
  if (!ready && !error) return ["Nightglass", "Database", "Detection (Triton)", "Video"].map(unknown);
  const apiItem = item("Nightglass", "ok", "Working");
  if (!ready) {
    const database =
      error.code === "database_unavailable"
        ? item("Database", "bad", "Not answering", NO_DATABASE)
        : unknown("Database");
    return [apiItem, database, unknown("Detection (Triton)"), unknown("Video")];
  }
  const part = (name, value, note) => {
    if (value === "available") return item(name, "ok", "Working");
    if (value === undefined || value === null) return item(name, "idle", "Unknown");
    return item(name, "bad", "Not answering", note);
  };
  return [
    apiItem,
    part("Database", ready.database, NO_DATABASE),
    part("Detection (Triton)", ready.triton, `Nothing can be detected without it. ${NEEDS_GPU} ${RESTART}`),
    part("Video", ready.runtime, `Pipelines cannot run without it. ${NEEDS_GPU} ${RESTART}`),
  ];
}
