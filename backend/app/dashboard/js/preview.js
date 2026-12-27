// What the preview area shows. Only pure functions, no page and no network.

// The same rule as the runtime (docs/adr/0004): as many rows as columns, so that each tile has the
// shape of the whole picture. Filled row by row, in the order of the cameras.
export function tiles(n) {
  if (n < 1) return [];
  const columns = Math.ceil(Math.sqrt(n));
  return Array.from({ length: n }, (_, i) => ({
    left: ((i % columns) * 100) / columns,
    top: (Math.floor(i / columns) * 100) / columns,
    width: 100 / columns,
    height: 100 / columns,
  }));
}

// The same tile, a little smaller: its edge has a trace of the next camera or of an unused tile.
const EDGE = 0.4; // percent of the whole picture
export function inside(tile) {
  if (tile.width === 100) return tile;
  const { left, top, width, height } = tile;
  return { left: left + EDGE, top: top + EDGE, width: width - 2 * EDGE, height: height - 2 * EDGE };
}

// CSS for a video in a box, so that one tile of the picture fills the box.
export const crop = ({ left, top, width, height }) => ({
  width: `${10000 / width}%`,
  height: `${10000 / height}%`,
  left: `${(-left * 100) / width}%`,
  top: `${(-top * 100) / height}%`,
});

const NO_PICTURE = {
  CREATED: ["Not started", null],
  STARTING: ["Starting", "The picture appears when the first camera sends video."],
  STOPPING: ["Stopping", null],
  STOPPED: ["Stopped", null],
  ERROR: ["Something went wrong", null],
};

// For one camera. `player`: connecting, live, stalled or failed. `offline`: whether it sends nothing.
// `waiting`: whether that is only because the run has just begun.
// Its picture may only be seen when `picture` is true: an old frame must never look live.
export function previewView({ state, player, offline = false, waiting = false, current = true }) {
  const none = (title, text = null) => ({ picture: false, title, text });
  if (!current && (offline || state !== "RUNNING")) return none("Unknown", "Nightglass cannot read the state now.");
  if (state !== "RUNNING") return none(...(NO_PICTURE[state] ?? ["No picture"]));
  if (offline) return none("No signal");
  if (waiting) return none("Connecting");
  if (player === "live") return { picture: true, title: null, text: null };
  if (player === "stalled") return none("The picture stopped", "Connecting again.");
  if (player === "failed") {
    return none("No picture", current ? "The pipeline runs, but its video does not reach this browser. Trying again." : "The video does not reach this browser. Trying again.");
  }
  return none("Connecting");
}

// The slider works in whole percent and starts at the pipeline's own threshold: below it the
// pipeline reports nothing. The lowest place stands for exactly that threshold.
export const lowestPercent = (threshold) => Math.round(threshold * 100);
export const toScore = (value, threshold) =>
  value <= lowestPercent(threshold) ? threshold : Math.min(value / 100, 1);

// The backend passes the video on (docs/adr/0006), so that it needs the same login as the page.
export function previewUrls(id, base = location.origin) {
  const url = (file) => new URL(`/preview/${id}/${file}`, base).href;
  return { webrtc: url("whep"), hls: url("index.m3u8") };
}
