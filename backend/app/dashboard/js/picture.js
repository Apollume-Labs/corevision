import { api } from "./api.js";
import { createPlayer, hls, webrtc } from "./player.js";
import { crop, inside, previewUrls } from "./preview.js";

let config = null; // where previews are, the same for all pipelines

// The picture of one pipeline: one connection and one video element, whatever is shown of it.
// The large view is that video, cut to one tile. The small views are drawn from the same video.
export function createPicture(video, onChange) {
  let askedAt = -Infinity;
  let player = null;
  let playing = null; // the run and port of the open player
  let current = null;
  const picture = { state: "connecting", via: null };

  function report(state, via = null) {
    Object.assign(picture, { state, via });
    onChange();
  }

  async function loadConfig() {
    if (Date.now() - askedAt < 5000) return;
    askedAt = Date.now();
    try {
      config = await api.config();
    } catch {
      report("failed");
    }
    if (config && current) follow(current);
  }

  // Play this pipeline while it runs. `null` ends it.
  function follow(pipeline) {
    current = pipeline;
    const running = pipeline?.state === "RUNNING";
    if (running && !config) loadConfig();
    const wanted = running && config ? `${pipeline.id} ${pipeline.started_at} ${pipeline.output_rtsp_port}` : null;
    if (wanted === playing) return;
    playing = wanted;
    player?.close();
    player = null;
    Object.assign(picture, { state: "connecting", via: null });
    if (!wanted) return;
    const urls = previewUrls(config, pipeline.output_rtsp_port);
    const transports = [];
    if (urls.webrtc && globalThis.RTCPeerConnection) transports.push(webrtc(urls.webrtc));
    if (urls.hls) transports.push(hls(urls.hls));
    player = createPlayer(video, transports, ({ state, via }) => report(state, via));
  }

  // `whole` keeps the edge of the tile, for a page that shows the picture up to its end.
  function select(tile, { whole = false } = {}) {
    for (const [side, value] of Object.entries(crop(whole ? tile : inside(tile)))) video.style.setProperty(side, value);
  }

  function draw(canvas, whole) {
    const tile = inside(whole);
    const { videoWidth, videoHeight } = video;
    if (!videoWidth || !canvas.clientWidth) return;
    const width = Math.round((tile.width / 100) * videoWidth);
    const height = Math.round((tile.height / 100) * videoHeight);
    const scale = Math.min(1, (canvas.clientWidth * devicePixelRatio) / width);
    const size = [Math.round(width * scale), Math.round(height * scale)];
    if (canvas.width !== size[0] || canvas.height !== size[1]) [canvas.width, canvas.height] = size;
    const x = (tile.left / 100) * videoWidth;
    const y = (tile.top / 100) * videoHeight;
    canvas.getContext("2d").drawImage(video, x, y, width, height, 0, 0, ...size);
  }

  return { picture, follow, select, draw };
}
