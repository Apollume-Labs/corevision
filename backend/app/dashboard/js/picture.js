import { createPlayer, hls, webrtc } from "./player.js";
import { crop, inside, previewUrls } from "./preview.js";

// The picture of one pipeline: one connection and one video element, whatever is shown of it.
// The large view is that video, cut to one tile. The small views are drawn from the same video.
export function createPicture(video, onChange) {
  let player = null;
  let playing = null; // the run and port of the open player
  const picture = { state: "connecting", via: null };

  function report(state, via = null) {
    Object.assign(picture, { state, via });
    onChange();
  }

  // Play this pipeline while it runs. `null` ends it.
  function follow(pipeline) {
    const wanted = pipeline?.state === "RUNNING" ? `${pipeline.id} ${pipeline.started_at} ${pipeline.output_rtsp_port}` : null;
    if (wanted === playing) return;
    playing = wanted;
    player?.close();
    player = null;
    Object.assign(picture, { state: "connecting", via: null });
    if (!wanted) return;
    const urls = previewUrls(pipeline.id);
    const transports = [];
    if (globalThis.RTCPeerConnection) transports.push(webrtc(urls.webrtc));
    transports.push(hls(urls.hls));
    player = createPlayer(video, transports, ({ state, via }) => report(state, via));
  }

  // `whole` keeps the edge of the tile, for a page that shows the picture up to its end.
  function select(tile, { whole = false } = {}) {
    for (const [side, value] of Object.entries(crop(whole ? tile : inside(tile)))) video.style.setProperty(side, value);
  }

  function draw(canvas, whole) {
    const tile = inside(whole);
    const { videoWidth, videoHeight } = video;
    if (!videoWidth || !canvas.clientWidth) return false;
    const width = Math.round((tile.width / 100) * videoWidth);
    const height = Math.round((tile.height / 100) * videoHeight);
    const scale = Math.min(1, (canvas.clientWidth * devicePixelRatio) / width);
    const size = [Math.round(width * scale), Math.round(height * scale)];
    if (canvas.width !== size[0] || canvas.height !== size[1]) [canvas.width, canvas.height] = size;
    const x = (tile.left / 100) * videoWidth;
    const y = (tile.top / 100) * videoHeight;
    canvas.getContext("2d").drawImage(video, x, y, width, height, 0, 0, ...size);
    return true;
  }

  return { picture, follow, select, draw };
}
