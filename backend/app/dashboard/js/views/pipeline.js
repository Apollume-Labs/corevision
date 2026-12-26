import { api } from "../api.js";
import { h, memo, replace } from "../dom.js";
import { clock, count, duration, number, percent } from "../format.js";
import { pipelineControls } from "../pipeline-actions.js";
import { pipelineForm } from "../pipeline-form.js";
import { createPlayer, hls, webrtc } from "../player.js";
import { previewUrls, previewView, tiles } from "../preview.js";
import { Sightings } from "../sightings.js";
import { cameraStatus, pipelineStatus } from "../status.js";
import { openStream, streamUrl } from "../stream.js";
import { announce, button, errorNote, loading, statusLabel } from "../widgets.js";

const SILENT = 4000; // no event of a camera for this long: its part of the picture is old
const HIDDEN = 30000; // a hidden page gives up its video and events after this long

export default function pipelinePage(root, page) {
  const id = page.param;
  let pipeline = null;
  let cameras = []; // of this pipeline, in its order
  let metrics = null;
  let config = null;

  // ---- Page

  const title = h("h1", { tabindex: "-1" }, "Pipeline");
  const state = h("div", {});
  const actions = h("div", { class: "actions" });
  const problem = h("div", {});
  const body = h("div", {}, loading("Loading the pipeline"));
  root.append(
    h("p", { class: "back" }, h("a", { href: "#/pipelines" }, "All pipelines")),
    h("div", { class: "page-head" }, title, state, actions),
    problem,
    body,
  );

  const video = h("video", { muted: true, autoplay: true, playsinline: true, hidden: true, "aria-label": "Live preview with detections" });
  const message = h("div", { class: "screen-message" });
  const covers = h("div", { class: "covers" });
  const screen = h("div", { class: "screen" }, video, covers, message);
  const caption = h("p", { class: "quiet" });
  const full = button("Full screen", () => screen.requestFullscreen?.().catch(() => announce("Full screen is not possible here")));
  const rtsp = h("code", { class: "mono" });
  const copy = button("Copy address", async () => {
    try {
      await navigator.clipboard.writeText(rtsp.textContent);
      announce("The address is copied");
      copy.textContent = "Copied";
    } catch {
      getSelection().selectAllChildren(rtsp);
      copy.textContent = "Selected, press Ctrl+C";
    }
    setTimeout(() => {
      copy.textContent = "Copy address";
    }, 2500);
  });
  const cameraBox = h("div", {});
  const metricBox = h("dl", { class: "metrics" });
  const eventState = h("p", { class: "quiet" });
  const byCamera = h("select", { id: "by-camera", onChange: drawEvents });
  const byClass = h("select", { id: "by-class", onChange: drawEvents });
  const eventBody = h("div", {});
  const layout = h(
    "div",
    { class: "watch" },
    h(
      "section",
      { class: "watch-picture", "aria-labelledby": "live" },
      h("h2", { id: "live", class: "visually-hidden" }, "Live preview"),
      screen,
      h("div", { class: "under-screen" }, caption, full),
    ),
    h(
      "div",
      { class: "watch-side" },
      h("section", { "aria-labelledby": "measured" }, h("h2", { id: "measured" }, "Measured now"), metricBox),
      h("section", { "aria-labelledby": "its-cameras" }, h("h2", { id: "its-cameras" }, "Cameras"), cameraBox),
      h(
        "section",
        { "aria-labelledby": "players" },
        h("h2", { id: "players" }, "In a video player"),
        h("p", { class: "address" }, rtsp),
        copy,
      ),
    ),
    h(
      "section",
      { class: "watch-events", "aria-labelledby": "seen" },
      h("h2", { id: "seen" }, "Detections"),
      eventState,
      h(
        "div",
        { class: "tools" },
        h("div", {}, h("label", { for: "by-camera" }, "Camera"), byCamera),
        h("div", {}, h("label", { for: "by-class" }, "Object"), byClass),
      ),
      eventBody,
    ),
  );

  // ---- State of the pipeline

  const controls = pipelineControls({
    prominent: true,
    changed: (next) => {
      pipeline = next;
      draw();
    },
    removed: () => {
      location.hash = "#/pipelines";
    },
    redraw(done) {
      drawHead();
      if (done) poll.now();
    },
    edit: () => pipelineForm({ pipeline, signal: page.signal, saved: (next) => ((pipeline = next), draw(), poll.now()) }),
  });
  const rebuildHead = memo(actions);

  const poll = page.poll(async () => {
    try {
      const [next, all] = await Promise.all([api.pipeline(id, page.signal), api.cameras(page.signal)]);
      metrics = next.state === "RUNNING" ? await api.metrics(id, page.signal).catch(() => null) : null;
      if (page.signal.aborted) return;
      pipeline = next;
      const known = new Map(all.map((c) => [c.id, c]));
      cameras = next.camera_ids.map((c) => known.get(c)).filter(Boolean);
      if (!layout.isConnected) replace(body, layout);
      draw();
    } catch (error) {
      if (page.signal.aborted) return;
      if (error.status === 404) {
        poll.stop();
        shutDown();
        replace(state);
        replace(actions);
        replace(problem);
        replace(body, h("div", { class: "empty" }, h("p", { class: "empty-title" }, "This pipeline does not exist"), h("p", {}, "It may have been deleted.")));
      } else if (!pipeline || error.code !== "network") {
        replace(pipeline ? problem : body, errorNote(error, { retry: () => poll.now() }));
      }
    }
  }, 2000);

  function draw() {
    if (!pipeline) return;
    title.textContent = pipeline.name;
    page.title(pipeline.name);
    drawHead();
    drawCameras();
    drawMetrics();
    drawFilters();
    follow();
    drawScreen();
    drawEvents();
    rtsp.textContent = `rtsp://${location.hostname}:${pipeline.output_rtsp_port}/live`;
  }

  function drawHead() {
    if (!pipeline) return;
    const doing = controls.busy.get(id);
    const failure = controls.errors.get(id);
    rebuildHead([pipeline.state, pipeline.missing, pipeline.name, doing], () => controls.buttons(pipeline));
    replace(state, statusLabel(doing ? { tone: "busy", label: doing } : pipelineStatus(pipeline.state)));
    replace(
      problem,
      pipeline.state === "ERROR" && h("div", { class: "note bad" }, h("p", {}, pipeline.last_error ?? "The pipeline failed. No reason was given.")),
      pipeline.missing.length > 0 && h("div", { class: "note bad" }, h("p", {}, `Deleted: ${pipeline.missing.join(", ")}. Edit the pipeline to choose others.`)),
      failure && !(pipeline.state === "ERROR" && pipeline.last_error === failure.message) && errorNote(failure),
    );
  }

  const rebuildCameras = memo(cameraBox);
  function drawCameras() {
    const running = pipeline.state === "RUNNING";
    const rows = cameras.map((c) => ({ name: c.name, ...cameraStatus(c), fps: running ? metrics?.fps_per_camera?.[c.id] : undefined }));
    rebuildCameras(rows, () =>
      rows.length === 0
        ? h("p", { class: "quiet" }, "None. Edit the pipeline to choose some.")
        : h(
            "ul",
            { class: "plain" },
            rows.map((c) =>
              h(
                "li",
                {},
                h("span", {}, c.name),
                statusLabel(c),
                (c.reason || c.fps !== undefined) && h("p", { class: "quiet" }, c.reason ?? `${number(c.fps, 1)} frames per second`),
              ),
            ),
          ),
    );
  }

  const rebuildMetrics = memo(metricBox);
  function drawMetrics() {
    const fps = Object.values(metrics?.fps_per_camera ?? {});
    const values = [
      ["Frames/s in total", fps.length > 0 ? number(fps.reduce((a, b) => a + b, 0), 1) : "–"],
      ["Detection time", Number.isFinite(metrics?.avg_inference_latency_ms) ? `${number(metrics.avg_inference_latency_ms)} ms` : "–"],
      ["Frames dropped", number(metrics?.frames_dropped ?? NaN)],
      ["Running for", duration(metrics?.pipeline_uptime_seconds ?? NaN)],
    ];
    rebuildMetrics(values, () => values.map(([label, value]) => h("div", {}, h("dt", {}, label), h("dd", {}, value))));
  }

  // ---- Live picture and events: open only while the pipeline runs and somebody looks

  let player = null;
  let playerState = { state: "connecting", via: null };
  let playing = null; // the run and the port of the open player
  let stream = null;
  let streamState = { state: "closed" };
  let hiddenSince = null;
  let runKey = null;
  let gap = false;
  const sightings = new Sightings(200);
  const heard = new Map(); // camera id -> when its last event came

  function follow() {
    const active = pipeline.state === "STARTING" || pipeline.state === "RUNNING";
    const watched = hiddenSince === null || Date.now() - hiddenSince < HIDDEN;
    if (pipeline.started_at && pipeline.started_at !== runKey) {
      if (runKey) sightings.newRun();
      runKey = pipeline.started_at;
      heard.clear();
    }
    if (active && watched && !stream && streamState.state !== "refused") {
      stream = openStream(streamUrl(id), { onEvent, onState: onStream });
    } else if (stream && !(active && watched)) closeStream();

    const wanted = pipeline.state === "RUNNING" && watched && config ? `${pipeline.started_at} ${pipeline.output_rtsp_port}` : null;
    if (wanted !== playing) {
      closePlayer();
      playing = wanted;
      if (wanted) startPlayer();
    }
    if (pipeline.state === "RUNNING" && !config) loadConfig();
  }

  let asking = false;
  async function loadConfig() {
    if (asking) return;
    asking = true;
    try {
      config = await api.config(page.signal);
      if (!page.signal.aborted) follow();
    } catch {
      if (!page.signal.aborted) {
        playerState = { state: "failed", via: null };
        drawScreen();
      }
    }
    asking = false;
  }

  function startPlayer() {
    const urls = previewUrls(config, pipeline.output_rtsp_port);
    const transports = [];
    if (urls.webrtc && globalThis.RTCPeerConnection) transports.push(webrtc(urls.webrtc));
    if (urls.hls) transports.push(hls(urls.hls));
    player = createPlayer(video, transports, (next) => {
      playerState = next;
      drawScreen();
    });
  }

  function closePlayer() {
    player?.close();
    player = null;
    playerState = { state: "connecting", via: null };
  }

  function closeStream() {
    const old = stream;
    stream = null;
    old?.close();
  }

  function shutDown() {
    closePlayer();
    playing = null;
    closeStream();
  }

  function onStream(next) {
    if (next.state === "waiting" && streamState.state === "open") gap = true;
    streamState = next;
    drawEvents();
  }

  let fresh = false;
  function onEvent(event) {
    if (event?.pipeline_id !== id) return;
    heard.set(event.camera_id, Date.now());
    fresh = sightings.add(event) || fresh;
  }

  // Events come many times a second. Drawing twice a second is enough to read them.
  const ticker = setInterval(() => {
    if (document.hidden || !pipeline || !layout.isConnected) return;
    if (fresh || sightings.size > 0) drawEvents();
    fresh = false;
    drawScreen();
  }, 500);

  function onVisibility() {
    hiddenSince = document.hidden ? Date.now() : null;
    if (document.hidden) setTimeout(() => !page.signal.aborted && pipeline && follow(), HIDDEN + 100);
    else {
      // Nothing could be heard meanwhile, so do not call the cameras silent at once.
      for (const camera of heard.keys()) heard.set(camera, Date.now());
      if (pipeline) follow();
    }
  }
  document.addEventListener("visibilitychange", onVisibility);
  page.onLeave(() => {
    clearInterval(ticker);
    document.removeEventListener("visibilitychange", onVisibility);
    shutDown();
  });

  // ---- Drawing the picture

  // A camera is out when the API says so, or when its events stop although the stream is open.
  function offline(camera) {
    if (camera.status === "offline") return true;
    const last = heard.get(camera.id);
    return streamState.state === "open" && last !== undefined && Date.now() - last > SILENT;
  }

  const rebuildCovers = memo(covers);
  const rebuildMessage = memo(message);
  function drawScreen() {
    if (!pipeline) return;
    const out = cameras.map(offline);
    const view = previewView({ state: pipeline.state, player: playerState.state, via: playerState.via, offline: out });
    video.hidden = !view.picture;
    full.hidden = !view.picture;
    message.hidden = view.picture;
    rebuildMessage([view.title, view.text], () => [h("p", { class: "screen-title" }, view.title), view.text && h("p", {}, view.text)]);
    const places = tiles(cameras.length);
    const covered = view.picture ? cameras.map((c, i) => ({ name: c.name, place: places[i], out: out[i] })).filter((c) => c.out) : [];
    rebuildCovers(covered, () =>
      covered.map(({ name, place }) => {
        const cover = h("div", { class: "cover" }, h("p", { class: "screen-title" }, "Camera offline"), h("p", {}, name));
        for (const [side, value] of Object.entries(place)) cover.style.setProperty(side, `${value}%`);
        return cover;
      }),
    );
    const ratio = `${pipeline.width} / ${pipeline.height}`;
    if (screen.style.aspectRatio !== ratio) screen.style.aspectRatio = ratio;
    caption.textContent = !view.live
      ? ""
      : page.health.reachable === false
        ? "Live picture. Whether each camera is online is not known right now."
        : view.delayed
          ? "Live, some seconds behind."
          : "Live";
  }

  // ---- Drawing the events

  function drawFilters() {
    options(byCamera, "All cameras", cameras.map((c) => [String(c.id), c.name]));
  }

  function options(select, all, entries) {
    const signature = JSON.stringify(entries);
    if (select.dataset.signature === signature) return;
    const value = select.value;
    select.dataset.signature = signature;
    replace(select, h("option", { value: "" }, all), entries.map(([v, label]) => h("option", { value: v }, label)));
    select.value = entries.some(([v]) => v === value) ? value : "";
  }

  const rebuildEvents = memo(eventBody);
  function drawEvents() {
    if (!pipeline) return;
    options(byClass, "All objects", sightings.classes().map((name) => [name, name]));
    const live = pipeline.state === "RUNNING" && streamState.state === "open";
    eventState.textContent = eventWords();
    const names = new Map(cameras.map((c) => [c.id, c.name]));
    const rows = sightings
      .rows({ camera: byCamera.value ? Number(byCamera.value) : null, name: byClass.value || null, live })
      .map((s) => ({
        id: s.id,
        time: clock(s.first * 1000),
        object: s.track === null ? (s.count > 1 ? `${s.class}, up to ${s.count}` : s.class) : `${s.class} ${s.track}`,
        camera: names.get(s.camera) ?? `Camera ${s.camera}`,
        score: percent(s.score),
        seen: s.inView ? "In view" : duration(s.last - s.first),
        inView: s.inView,
      }));
    rebuildEvents(rows, () =>
      rows.length === 0
        ? h("p", { class: "quiet" }, sightings.size > 0 ? "Nothing matches these filters." : live ? "Nothing detected so far." : "No detections to show.")
        : h(
            "table",
            { class: "events" },
            h("caption", { class: "visually-hidden" }, "Detected objects, newest first"),
            h("thead", {}, h("tr", {}, ["Since", "Object", "Camera", "Best score", "Seen for"].map((t) => h("th", { scope: "col" }, t)))),
            h(
              "tbody",
              {},
              rows.map((r) =>
                h("tr", { class: r.inView ? "in-view" : "" }, h("td", {}, r.time), h("td", {}, r.object), h("td", {}, r.camera), h("td", {}, r.score), h("td", {}, r.seen)),
              ),
            ),
          ),
    );
  }

  function eventWords() {
    const kept = sightings.dropped > 0 ? ` The newest ${sightings.limit} are kept.` : "";
    if (pipeline.state !== "RUNNING") {
      return sightings.size > 0 ? `The pipeline does not run. This is the list from before.${kept}` : "Detections appear here while the pipeline runs.";
    }
    switch (streamState.state) {
      case "open":
        return `Live, newest first.${gap ? " The connection was lost for a while, so some may be missing." : ""}${kept}`;
      case "waiting": {
        const seconds = Math.max(0, Math.ceil((streamState.retryAt - Date.now()) / 1000));
        return `Connection lost. New detections are missing. Next try in ${count(seconds, "second")}.`;
      }
      case "refused":
        return `No live detections: ${streamState.reason}`;
      default:
        return "Connecting to the live detections.";
    }
  }
}
