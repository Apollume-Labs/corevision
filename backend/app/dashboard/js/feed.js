import { onReach } from "./api.js";
import { Beginnings, cameraNow as judge } from "./camera-now.js";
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
      feeds.set(id, { stream: null, state: { state: "closed" }, sightings: new Sightings(200), heard: new Map(), runs: new Runs(), frames: new Map(), gap: false, interval: 0, rates: null, ratesAt: 0 });
    }
    const feed = feeds.get(id);
    feed.interval = pipeline.infer_interval;
    feed.sightings.skipsFrames = feed.interval > 0;
    const newRun = () => {
      feed.sightings.newRun();
      feed.heard.clear();
      feed.rates = null;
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

// The measured frame rates of the cameras, for isSilent.
export function setRates(id, rates) {
  const feed = feeds.get(id);
  if (feed) Object.assign(feed, { rates, ratesAt: Date.now() });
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
