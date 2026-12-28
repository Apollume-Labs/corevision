import { onReach } from "./api.js";
import { Beginnings, cameraNow as judge } from "./camera-now.js";
import { History } from "./history.js";
import { Runs } from "./runs.js";
import { silentAfter } from "./silence.js";
import { Sightings } from "./sightings.js";
import { store, subscribe } from "./store.js";
import { openStream, streamUrl } from "./stream.js";

// Listens to the detections of every active pipeline from the moment this page is opened, whichever
// screen is shown. There is no older history: the API does not keep any.

const HIDDEN = 30000; // a page in the background stops listening after this long
const RATES = 8000; // measured frame rates are old after this long

const feeds = new Map(); // pipeline id -> feed
const beginnings = new Beginnings();
export const openedAt = Date.now();
let hiddenSince = document.hidden ? Date.now() : null;

export const inBackground = () => hiddenSince !== null && Date.now() - hiddenSince >= HIDDEN;

// A camera counts as silent from now on, not from its last event.
function notSilentYet({ heard }) {
  for (const camera of heard.keys()) heard.set(camera, Date.now());
}

// The last events of each camera, for a picture that comes later than they do.
const RECENT = 2000;
function keepEvent(events, event) {
  if (!Array.isArray(event.detections)) return;
  const now = Date.now();
  const list = events.get(event.camera_id) ?? [];
  list.push({ event, at: now });
  while (list.length > 1 && now - list[1].at > RECENT) list.shift();
  events.set(event.camera_id, list);
}

function follow() {
  if (!store.pipelines) return;
  beginnings.update(store.pipelines);
  const ids = new Set(store.pipelines.map((p) => p.id));
  for (const [id, feed] of feeds) {
    if (ids.has(id)) continue;
    feed.stream?.close();
    feeds.delete(id);
  }
  for (const pipeline of store.pipelines) {
    const { id } = pipeline;
    if (!feeds.has(id)) {
      feeds.set(id, { stream: null, state: { state: "closed" }, sightings: new Sightings(200), heard: new Map(), history: new History(), events: new Map(), runs: new Runs(), frames: new Map(), gap: false, interval: 0, rates: null, ratesAt: 0, measured: null });
    }
    const feed = feeds.get(id);
    feed.interval = pipeline.infer_interval;
    feed.sightings.skipsFrames = feed.interval > 0;
    const newRun = () => {
      feed.sightings.newRun();
      feed.heard.clear();
      feed.events.clear();
      feed.rates = null;
      feed.measured = null;
    };
    if (feed.runs.update(pipeline)) newRun();
    const wanted = (pipeline.state === "STARTING" || pipeline.state === "RUNNING") && !inBackground();
    if (wanted && !feed.stream) {
      feed.stream = openStream(streamUrl(id), {
        onEvent(event) {
          if (event?.pipeline_id !== id) return;
          feed.heard.set(event.camera_id, Date.now());
          if (event.frame_width > 0 && event.frame_height > 0) feed.frames.set(event.camera_id, event.frame_width / event.frame_height);
          feed.sightings.add(event);
          feed.history.add(event);
          keepEvent(feed.events, event);
        },
        onNewRun() {
          feed.runs.begin();
          newRun();
        },
        onState(next) {
          if (next.state === "waiting" && feed.state.state === "open") feed.gap = true;
          if (next.state === "open") notSilentYet(feed); // the last events are from before the connection was lost
          feed.state = next;
        },
      });
    } else if (!wanted && feed.stream) {
      if (inBackground()) feed.gap = true;
      feed.stream.close();
      feed.stream = null;
    }
  }
}

document.addEventListener("visibilitychange", () => {
  hiddenSince = document.hidden ? Date.now() : null;
  if (document.hidden) setTimeout(follow, HIDDEN + 100);
  else {
    // Timers were slow in the background, so do not call the cameras silent at once.
    feeds.forEach(notSilentYet);
    follow();
  }
});

export function startFeed() {
  subscribe(follow);
  onReach((ok) => ok && feeds.forEach((feed) => feed.stream?.now()));
}

export const feedState = (id) => feeds.get(id)?.state ?? { state: "closed" };
export const hadGap = (id) => feeds.get(id)?.gap ?? false;

// Width / height of a camera's own picture, from its events. Null before the first one.
export const aspectOf = (id, cameraId) => feeds.get(id)?.frames.get(cameraId) ?? null;

// Whether the run of this pipeline has only just begun.
export const isBeginning = (id) => beginnings.has(id);

// What the API measured last: the frame rates are for isSilent, the rest is for `measured`.
export function setMeasured(id, metrics) {
  const feed = feeds.get(id);
  if (feed) Object.assign(feed, { rates: metrics.fps_per_camera, ratesAt: Date.now(), measured: metrics });
}

// Null when nothing current is known.
export function measured(id) {
  const feed = feeds.get(id);
  return feed?.measured && Date.now() - feed.ratesAt < RATES ? feed.measured : null;
}

// The camera as it is now, see camera-now.js.
export const cameraNow = (camera) =>
  judge(camera, store.pipelines ?? [], {
    isBeginning,
    hasSent: (id, cameraId) => feeds.get(id)?.heard.has(cameraId) ?? false,
  });

export function isSilent(id, cameraId) {
  const feed = feeds.get(id);
  const last = feed?.heard.get(cameraId);
  if (feed?.state.state !== "open" || last === undefined) return false;
  const now = Date.now();
  const fps = now - feed.ratesAt < RATES ? feed.rates?.[cameraId] : null;
  return now - last > silentAfter(feed.interval, fps);
}

// The newest event of a camera that is at least `late` ms old, or null when the camera is silent.
export function recent(id, cameraId, late = 0) {
  const feed = feeds.get(id);
  const list = feed?.events.get(cameraId);
  if (!list || feed.state.state !== "open" || isSilent(id, cameraId)) return null;
  const now = Date.now();
  return list.findLast(({ at }) => now - at >= late)?.event ?? null;
}

// The objects in view now, from the score on that the picture shows.
export function inView(pipeline) {
  const min = feeds.get(pipeline.id)?.measured?.display_min_score ?? pipeline.threshold;
  return pipeline.camera_ids.flatMap((camera) => recent(pipeline.id, camera)?.detections ?? []).filter((d) => d.score >= min);
}

// Whether any event of this run has come, so that "0 in view" is known and not only a guess.
export const hasEvents = (id) => (feeds.get(id)?.events.size ?? 0) > 0;

export const lanes = (id, cameraId, options) => feeds.get(id)?.history.lanes(cameraId, options) ?? [];

// A followed object of the current run with its first and last time, or null. The key is that of `seen`.
export const sightingOf = (id, cameraId, track) => feeds.get(id)?.sightings.entryOf(cameraId, track) ?? null;
export function keyOf(id, cameraId, track) {
  const entry = sightingOf(id, cameraId, track);
  return entry && `${id}-${entry.id}`;
}

// When the last event of a camera came, or null.
export const lastHeard = (id, cameraId) => feeds.get(id)?.events.get(cameraId)?.at(-1).at ?? null;

// Seen objects of these pipelines, newest first.
export function seen(pipelines, filter = {}) {
  return pipelines
    .flatMap(({ id, state }) => {
      const feed = feeds.get(id);
      const live = state === "RUNNING" && feed?.state.state === "open";
      return feed ? feed.sightings.rows({ ...filter, live }).map((row) => ({ ...row, key: `${id}-${row.id}`, pipeline: id })) : [];
    })
    .sort((a, b) => b.first - a.first);
}
