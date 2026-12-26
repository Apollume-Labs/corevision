// What the states of the API mean to a person. `tone` is ok, busy, bad or idle.

export const ACTIVE = new Set(["STARTING", "RUNNING", "STOPPING"]);

const PIPELINE = {
  CREATED: ["idle", "Not started"],
  STARTING: ["busy", "Starting"],
  RUNNING: ["ok", "Running"],
  STOPPING: ["busy", "Stopping"],
  STOPPED: ["idle", "Stopped"],
  ERROR: ["bad", "Failed"],
};

export function pipelineStatus(state) {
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

export function cameraStatus(camera) {
  if (!camera.enabled) return { tone: "idle", label: "Disabled", reason: null };
  if (camera.status === "online") return { tone: "ok", label: "Online", reason: null };
  if (camera.status === "offline") {
    return { tone: "bad", label: "Offline", reason: camera.status_reason ?? "The camera does not answer." };
  }
  return { tone: "idle", label: "Not checked", reason: camera.status_reason ?? null };
}

export function modelStatus(status) {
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

// `ready` is the answer of /health/ready, `error` what it failed with, `reachable` whether the API
// answers at all. Before the first answer both are empty.
export function systemHealth({ ready = null, error = null, reachable = null }) {
  const item = (name, tone, label, note = null) => ({ name, tone, label, note });
  const unknown = (name) => item(name, "idle", reachable === null ? "Checking" : "Unknown");
  if (reachable === false) {
    return [
      item("Nightglass API", "bad", "Not answering", "Start Nightglass. This page reconnects by itself."),
      unknown("Database"),
      unknown("Triton"),
      unknown("Video runtime"),
    ];
  }
  if (!ready && !error) return ["Nightglass API", "Database", "Triton", "Video runtime"].map(unknown);
  const apiItem = item("Nightglass API", "ok", "Working");
  if (!ready) {
    const database =
      error.code === "database_unavailable"
        ? item("Database", "bad", "Not answering", "Cameras, models and pipelines cannot be read now.")
        : unknown("Database");
    return [apiItem, database, unknown("Triton"), unknown("Video runtime")];
  }
  const part = (name, value, note) => {
    if (value === "available") return item(name, "ok", "Working");
    if (value === undefined || value === null) return item(name, "idle", "Unknown");
    return item(name, "bad", "Not answering", note);
  };
  return [
    apiItem,
    part("Database", ready.database, "Cameras, models and pipelines cannot be read now."),
    part("Triton", ready.triton, "Pipelines cannot detect anything without it."),
    part("Video runtime", ready.runtime, "Pipelines cannot run without it."),
  ];
}
