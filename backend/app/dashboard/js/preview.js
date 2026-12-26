// What the preview area shows. Only pure functions, no page and no network.

// The same rule as the runtime (docs/adr/0004): filled row by row, in the order of the cameras.
export function tiles(n) {
  if (n < 1) return [];
  const columns = Math.ceil(Math.sqrt(n));
  const rows = Math.ceil(n / columns);
  return Array.from({ length: n }, (_, i) => ({
    left: ((i % columns) * 100) / columns,
    top: (Math.floor(i / columns) * 100) / rows,
    width: 100 / columns,
    height: 100 / rows,
  }));
}

const NO_PICTURE = {
  CREATED: ["Not started", "Start the pipeline to see its cameras here."],
  STARTING: ["Starting", "The picture appears once the first camera sends video."],
  STOPPING: ["Stopping", null],
  STOPPED: ["Stopped", "Start the pipeline to see its cameras here."],
  ERROR: ["Failed", "The reason is shown above."],
};

// `player`: connecting, live, stalled or failed. `offline`: one boolean per camera.
// The picture may only be seen when `picture` is true: an old frame must never look live.
export function previewView({ state, player, offline = [], via = null }) {
  if (state !== "RUNNING") {
    const [title, text] = NO_PICTURE[state] ?? ["No picture", null];
    return { picture: false, live: false, title, text };
  }
  if (offline.length > 0 && offline.every(Boolean)) {
    const title = offline.length === 1 ? "Camera offline" : "All cameras offline";
    return { picture: false, live: false, title, text: "Nightglass keeps trying to reach the camera." };
  }
  if (player === "live") return { picture: true, live: true, title: null, text: null, delayed: via === "hls" };
  if (player === "stalled") {
    return { picture: false, live: false, title: "The picture stopped", text: "Connecting again." };
  }
  if (player === "failed") {
    return {
      picture: false,
      live: false,
      title: "No picture",
      text: "The pipeline runs, but its video does not reach this browser. Trying again.",
    };
  }
  return { picture: false, live: false, title: "Connecting to the video", text: null };
}

export function previewUrls(config, port) {
  const url = (base, rest) => (base ? `${String(base).replace(/\/+$/, "")}/live/${port}${rest}` : null);
  return {
    webrtc: url(config?.webrtc_url, "/whep"),
    hls: url(config?.hls_url, "/index.m3u8"),
  };
}
