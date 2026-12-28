import { around } from "./follow.js";
import { inside, tiles } from "./preview.js";
import { createPicture } from "./picture.js";
import { h, setText } from "./dom.js";
import { inBackground, recent } from "./feed.js";
import { camerasOf } from "./store.js";
import { button } from "./widgets.js";

// Pictures from the live video of the pipelines: of a camera, and cut out around an object. They are only
// kept in the memory of this page, never saved and never sent.

const PLAYING = 9; // videos at once, so that a computer with many pipelines stays quick
const KEPT = 400; // cut-out objects
const SIDE = 176; // pixels of a cut-out
const WIDE = 640; // pixels of the last picture of a camera
const LATE = 300; // ms: the video reaches the browser this much later than the event about the same picture

const last = new Map(); // camera id -> canvas
const cuts = new Map(); // sighting key -> { canvas, score, name }, oldest first
const kinds = new Map(); // class -> canvas, the best one so far
const scores = new Map(); // class -> its score

export const lastPicture = (camera) => last.get(camera) ?? null;
export const cutOf = (key) => cuts.get(key)?.canvas ?? null;
export const pictureOfKind = (name) => kinds.get(name) ?? null;

// A copy, because one element can only be in one place.
export function copyOf(canvas, props = {}) {
  const copy = h("canvas", { width: canvas.width, height: canvas.height, "aria-hidden": "true", ...props });
  copy.getContext("2d").drawImage(canvas, 0, 0);
  return copy;
}

export function forget(camera) {
  last.delete(camera);
}

function canvasOf(width, height) {
  return h("canvas", { width, height });
}

// Keeps the picture of one camera of a playing video.
export function keepPicture(video, tile, camera) {
  if (!video.videoWidth) return;
  const { left, top, width, height } = inside(tile);
  const [w, height_] = [(width / 100) * video.videoWidth, (height / 100) * video.videoHeight];
  const canvas = last.get(camera) ?? canvasOf(WIDE, Math.round((WIDE * height_) / w));
  canvas.getContext("2d").drawImage(video, (left / 100) * video.videoWidth, (top / 100) * video.videoHeight, w, height_, 0, 0, canvas.width, canvas.height);
  last.set(camera, canvas);
}

// Draws a square around `xyxy` into a canvas. `event` has the size of the camera's own picture.
export function cutInto(canvas, video, tile, xyxy, { frame_width: width, frame_height: height }) {
  if (!video.videoWidth || !width || !height) return false;
  // The camera's picture is centred in its tile, with black bars when the shape differs.
  const box = { width: (tile.width / 100) * video.videoWidth, height: (tile.height / 100) * video.videoHeight };
  const scale = Math.min(box.width / width, box.height / height);
  const left = (tile.left / 100) * video.videoWidth + (box.width - width * scale) / 2;
  const top = (tile.top / 100) * video.videoHeight + (box.height - height * scale) / 2;
  const part = around(xyxy, width, height);
  const size = part.width * width * scale;
  canvas.getContext("2d").drawImage(video, left + part.left * width * scale, top + part.top * height * scale, size, size, 0, 0, canvas.width, canvas.height);
  return true;
}

// The event about the picture that is shown now.
export const shownEvent = (pipeline, camera) => recent(pipeline, camera, LATE);

// Cuts out the objects that have no picture yet, or were seen better since. `keyOf` gives the sighting.
export function keepCuts(video, tile, pipeline, camera, keyOf) {
  const event = shownEvent(pipeline.id, camera);
  if (!event || !video.videoWidth) return;
  let left = 8; // for each call, so that the page stays quick
  const all = event.detections.map((d) => {
    const key = Number.isInteger(d.track_id) ? keyOf(camera, d.track_id) : null;
    return { d, key, known: key && cuts.get(key) };
  });
  // Those without a picture first: some are only in view for a moment.
  for (const { d, key, known } of all.sort((a, b) => Boolean(a.known) - Boolean(b.known))) {
    const best = scores.get(d.class) ?? 0;
    if ((!key || (known && d.score < known.score + 0.05)) && d.score < best + 0.02) continue;
    if (left-- === 0) return;
    const canvas = canvasOf(SIDE, SIDE);
    if (!cutInto(canvas, video, tile, d.xyxy, event)) return;
    if (key) {
      cuts.delete(key);
      cuts.set(key, { canvas, score: d.score });
      if (cuts.size > KEPT) cuts.delete(cuts.keys().next().value);
    }
    if (d.score > best) {
      kinds.set(d.class, canvas);
      scores.set(d.class, d.score);
    }
  }
}

// Plays the video of several pipelines, hidden, for a page that shows parts of them. `changed` is called when
// a picture begins or ends.
export function createPictures(root, changed) {
  const playing = new Map(); // pipeline id -> { video, picture }
  const store = h("div", { class: "videos", "aria-hidden": "true" });
  root.append(store);
  // With less motion each picture is drawn once, and stands still until somebody presses Play.
  const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
  let moving = !calm;
  const drawn = new WeakSet();
  const play = button("Play", () => {
    moving = !moving;
    setText(play, moving ? "Pause" : "Play");
    play.setAttribute("aria-label", moving ? "Pause the pictures" : "Play the pictures");
  }, { "data-key": "play", "aria-label": "Play the pictures" });
  play.hidden = !calm;

  function follow(pipelines) {
    const wanted = inBackground() ? [] : pipelines.filter((p) => p.state === "RUNNING").slice(0, PLAYING);
    for (const [id, { picture, video }] of playing) {
      if (wanted.some((p) => p.id === id)) continue;
      picture.follow(null);
      video.remove();
      playing.delete(id);
    }
    for (const pipeline of wanted) {
      if (!playing.has(pipeline.id)) {
        const video = h("video", { muted: true, autoplay: true, playsinline: true, tabindex: "-1" });
        store.append(video);
        playing.set(pipeline.id, { video, picture: createPicture(video, changed) });
      }
      playing.get(pipeline.id).picture.follow(pipeline);
    }
  }

  return {
    follow,
    play, // the button for it, hidden when nobody asked for less motion
    state: (id) => playing.get(id)?.picture.picture.state ?? "connecting",
    videoOf: (id) => playing.get(id)?.video ?? null,
    // One camera of a pipeline into a canvas.
    draw(pipeline, index, canvas) {
      const own = playing.get(pipeline.id);
      if (own?.picture.picture.state !== "live" || (!moving && drawn.has(canvas))) return;
      if (own.picture.draw(canvas, tiles(pipeline.camera_ids.length)[index])) drawn.add(canvas);
    },
    // For lastPicture, cutOf and pictureOfKind. `usable` says which cameras send a picture now.
    keep(pipelines, usable, keyOf) {
      for (const pipeline of pipelines) {
        const own = playing.get(pipeline.id);
        if (own?.picture.picture.state !== "live") continue;
        const places = tiles(pipeline.camera_ids.length);
        camerasOf(pipeline).forEach((camera, i) => {
          if (!usable(pipeline, camera)) return;
          keepPicture(own.video, places[i], camera.id);
          keepCuts(own.video, places[i], pipeline, camera.id, (id, track) => keyOf(pipeline, id, track));
        });
      }
    },
    stop() {
      for (const { picture } of playing.values()) picture.follow(null);
      playing.clear();
      store.remove();
    },
  };
}
