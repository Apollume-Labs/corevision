// What the state of a camera means now. The API keeps the last one it was told: by the video runtime
// while a pipeline runs, otherwise by the last check. Only pure code, no page and no network.

const BEGINNING = 10000; // a camera may need this long until its first picture

// Which runs have only just begun. By the clock of this page, because the server's may differ.
export class Beginnings {
  #runs = new Map(); // pipeline id -> { run, since }, `run` is null while it is not running

  update(pipelines, now = Date.now()) {
    const before = this.#runs;
    this.#runs = new Map(pipelines.map((p) => [p.id, this.#next(before.get(p.id), p, now)]));
  }

  #next(known, { state, started_at: startedAt }, now) {
    if (state !== "RUNNING") return { run: null, since: -Infinity };
    if (known?.run === startedAt) return known;
    if (known) return { run: startedAt, since: now };
    // It ran before this page was opened.
    const age = now - Date.parse(startedAt);
    return { run: startedAt, since: age >= 0 ? now - age : -Infinity };
  }

  has(id, now = Date.now()) {
    return now - (this.#runs.get(id)?.since ?? -Infinity) < BEGINNING;
  }
}

// The camera with two changes: `watched` says whether a running pipeline reports its state, and
// "no video received" at the beginning of a run is "connecting", or "online" when it has sent already.
export function cameraNow(camera, pipelines, { isBeginning, hasSent }) {
  const running = pipelines.filter((p) => p.state === "RUNNING" && p.camera_ids.includes(camera.id));
  const now = { ...camera, watched: running.length > 0 };
  if (camera.status !== "offline" || !/no video received/i.test(camera.status_reason ?? "")) return now;
  const begins = running.find((p) => isBeginning(p.id));
  if (!begins) return now;
  return { ...now, status: hasSent(begins.id, camera.id) ? "online" : "connecting", status_reason: null };
}
