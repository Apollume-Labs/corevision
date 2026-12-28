import { api } from "../api.js";
import { h, memo, setText } from "../dom.js";
import { capital, clock, percent } from "../format.js";
import { cameraNow, feedState, inBackground, isSilent, seen, setRates } from "../feed.js";
import { createPicture } from "../picture.js";
import { pipelineControls } from "../pipeline-actions.js";
import { lowestPercent, previewView, tiles, toScore } from "../preview.js";
import { createScene } from "../scene.js";
import { ACTIVE, cameraHelp, pipelineStatus, sortPipelines } from "../status.js";
import { camerasOf, isCurrent, pipelineById, put, refresh, store, subscribe } from "../store.js";
import { announce, button, empty, errorNote, loading, setDisabled, statusLabel } from "../widgets.js";

export default function live(root, page) {
  let [pipelineId = null, cameraId = null] = page.params;
  let asked = pipelineId !== null; // for this pipeline and no other
  let pipeline = null;
  let cameras = [];

  // ---- Page

  const title = h("h1", { tabindex: "-1" }, "Live");
  const other = h("div", {}, loading("Loading"));
  const video = h("video", { muted: true, autoplay: true, playsinline: true, "aria-hidden": "true", tabindex: "-1" });
  const message = h("div", { class: "screen-message" });
  const frame = h("div", { class: "frame" }, video); // has the shape of one camera, also in full screen
  const screen = h("div", { class: "screen" }, frame, message);
  const line = h("div", { class: "live-line" });
  const full = button("Full screen", () => screen.requestFullscreen?.().catch(() => announce("Full screen is not possible here")));
  full.hidden = !document.fullscreenEnabled;
  const problem = h("div", {});
  const slider = createSlider();
  const below = h("div", {});
  const actions = h("div", { class: "actions" }, full);
  const chooser = h("select", { id: "pipeline-choice", onChange: () => show(Number(chooser.value), null) });
  const choice = h("div", { class: "field" }, h("label", { for: "pipeline-choice" }, "Pipeline"), chooser);
  const grid = h("div", { class: "tiles" });
  const justSeen = h("div", {});
  const layout = h(
    "div",
    { class: "live", hidden: true },
    h(
      "section",
      { class: "live-picture", "aria-label": "Chosen camera" },
      screen,
      h("div", { class: "live-head" }, h("div", {}, title, line), actions),
      problem,
      below,
      slider.element,
    ),
    h(
      "div",
      { class: "live-side" },
      h("section", { "aria-labelledby": "cams" }, choice, h("h2", { id: "cams" }, "Cameras"), grid),
      h(
        "section",
        { "aria-labelledby": "just-seen" },
        h("div", { class: "section-head" }, h("h2", { id: "just-seen" }, "Just seen"), h("a", { href: "#/events" }, "All events")),
        justSeen,
      ),
    ),
  );
  const firstTitle = h("h1", { tabindex: "-1" }, "Live");
  const scene = createScene(); // while nothing runs
  page.onLeave(scene.stop);
  const start = h("div", { class: "start" }, scene.element, firstTitle, other);
  root.append(start, layout);

  const controls = pipelineControls({ changed: (p) => put("pipelines", p), redraw: update });
  const { picture, follow, select, draw } = createPicture(video, () => {
    if (!pipeline) return;
    paint();
    drawTiles();
    drawScreen();
  });

  // ---- What extensions add to the large picture

  const layers = new Map();
  const attempt = (part, work) => {
    try {
      work();
    } catch (error) {
      console.error("A part of an extension does not work", error);
      const layer = layers.get(part);
      layer?.over?.remove();
      layer?.below?.remove();
      layer?.action?.remove();
      layers.set(part, null);
    }
  };
  function addLayers() {
    for (const part of page.extensions.liveLayers(layers)) {
      attempt(part, () => {
        const layer = part.liveLayer(page);
        layers.set(part, layer);
        if (layer.over) frame.append(layer.over);
        if (layer.below) below.append(layer.below);
        if (layer.action) full.before(layer.action);
      });
    }
    drawScreen();
  }
  page.onLeave(page.extensions.subscribe(addLayers));

  // ---- What is shown

  function show(nextPipeline, nextCamera) {
    pipelineId = nextPipeline;
    cameraId = nextCamera;
    asked = true;
    history.replaceState(null, "", `#/live/${nextPipeline}${nextCamera ? `/${nextCamera}` : ""}`);
    slider.reset();
    update();
  }

  // The start or the picture. What had the keyboard focus may be hidden now, then go to the title.
  function open(part) {
    const old = part === start ? layout : start;
    const hadFocus = old.contains(document.activeElement);
    old.hidden = true;
    part.hidden = false;
    if (hadFocus) part.querySelector("h1").focus();
  }

  const rebuildOther = memo(other);
  function update() {
    if (page.signal.aborted) return; // an answer that came after the page was left
    if (!store.pipelines) {
      if (store.error) {
        open(start);
        rebuildOther(["error", store.error.message], () => errorNote(store.error, { retry: refresh }));
      }
      return;
    }
    // Stay with the pipeline that is being watched, also when it stops.
    if (!asked && !pipelineById(pipelineId)) {
      pipelineId = sortPipelines(store.pipelines).find((p) => ACTIVE.has(p.state))?.id ?? null;
      cameraId = null;
    }
    pipeline = pipelineById(pipelineId);
    if (!pipeline) {
      follow(null);
      page.title("Live");
      if (asked) rebuildOther("gone", doesNotExist);
      else rebuildOther([store.pipelines, store.cameras, controls.signature(), isCurrent()], nothingRunning);
      open(start);
      return;
    }
    cameras = camerasNow();
    if (!cameras.some((c) => c.id === cameraId)) cameraId = cameras[0]?.id ?? null;
    follow(inBackground() ? null : pipeline);
    drawChooser();
    drawTiles();
    drawScreen();
    drawSeen();
    slider.update();
    open(layout);
  }

  const doesNotExist = () => empty("This pipeline does not exist.", "It may have been deleted.", h("a", { href: "#/" }, "Go to the live page"));

  function nothingRunning() {
    if (store.pipelines.length === 0) {
      return empty(
        "Set up your first camera",
        "Three steps, then you see your cameras here with everything that is detected.",
        h(
          "ol",
          { class: "steps" },
          h("li", {}, h("a", { href: "#/cameras" }, store.cameras.length > 0 ? `Cameras (${store.cameras.length} added)` : "Add a camera")),
          h("li", {}, h("a", { href: "#/models" }, "Add a detection model")),
          h("li", {}, h("a", { href: "#/pipelines" }, "Create a pipeline and start it")),
        ),
      );
    }
    return [
      h("p", { class: "lead" }, "Nothing is running. Start a pipeline to see its cameras."),
      h(
        "ul",
        { class: "rows" },
        sortPipelines(store.pipelines).map((p) =>
          h(
            "li",
            { class: "row" },
            h(
              "div",
              { class: "row-main" },
              h("h2", {}, h("a", { href: `#/pipelines/${p.id}`, "data-key": `p:${p.id}` }, p.name)),
              h("p", { class: "quiet" }, camerasOf(p).map((c) => c.name).join(", ")),
              controls.reason(p),
            ),
            statusLabel(controls.status(p)),
            h("div", { class: "actions" }, controls.main(p)),
          ),
        ),
      ),
    ];
  }

  // ---- The large picture

  const camerasNow = () => camerasOf(pipeline).map(cameraNow);
  const isWaiting = (camera) => camera.status === "connecting";
  const isOut = (camera) => camera.status === "offline" || isSilent(pipeline.id, camera.id);
  const chosen = () => cameras.find((c) => c.id === cameraId) ?? null;

  const rebuildMessage = memo(message);
  const rebuildLine = memo(line);
  const rebuildProblem = memo(problem);
  function drawScreen() {
    if (!pipeline) return;
    const camera = chosen();
    const out = camera !== null && isOut(camera);
    const view = previewView({ state: pipeline.state, player: picture.state, offline: out, waiting: camera !== null && isWaiting(camera), current: isCurrent() });
    const place = tiles(cameras.length)[cameras.indexOf(camera)];
    if (place) select(place);
    const ratio = place ? (place.width * pipeline.width) / (place.height * pipeline.height) : 16 / 9;
    screen.style.setProperty("--ratio", String(ratio));
    video.classList.toggle("covered", !view.picture);
    message.hidden = view.picture;
    setDisabled(full, !view.picture);
    setText(title, camera?.name ?? pipeline.name);
    page.title(camera ? `${camera.name}, live` : "Live");

    rebuildMessage([view, pipeline.state, out && isCurrent() && camera, controls.signature()], () => {
      const help = out && isCurrent() && pipeline.state === "RUNNING" ? cameraHelp(camera.status === "offline" ? camera.status_reason : "no video received") : null;
      return [
        h("p", { class: "screen-title" }, view.title),
        help && [h("p", {}, help.wrong), h("p", {}, help.check), help.keepsTrying && h("p", {}, "CoreVision keeps trying.")],
        view.text && h("p", {}, view.text),
        pipeline.state !== "RUNNING" && controls.main(pipeline, "primary"),
      ];
    });
    const label = view.picture ? { tone: "ok", label: "Live" } : pipeline.state === "RUNNING" ? { tone: !isCurrent() ? "idle" : out ? "bad" : "busy", label: view.title } : controls.status(pipeline);
    rebuildLine([label, pipeline.name, view.picture, picture.via], () => [
      statusLabel(label),
      h("a", { href: `#/pipelines/${pipeline.id}`, "data-key": `line:${pipeline.id}` }, pipeline.name),
      view.picture && picture.via === "hls" && h("span", {}, "Some seconds behind"),
    ]);
    rebuildProblem([pipeline.state, pipeline.last_error, pipeline.missing, cameras.map((c) => c.name), controls.signature()], () => controls.note(pipeline));
    for (const [part, layer] of layers) {
      // `place` is the part of the preview that shows this camera, in percent.
      if (layer) attempt(part, () => layer.show({ pipeline, camera, place: place ?? null, picture: view.picture, current: isCurrent() }));
    }
  }

  // ---- The grid of cameras

  function drawChooser() {
    const names = sortPipelines(store.pipelines).filter((p) => ACTIVE.has(p.state) || p.id === pipelineId);
    choice.hidden = names.length < 2;
    fill(names.map((p) => [String(p.id), p.state === "RUNNING" || !isCurrent() ? p.name : `${p.name} (${pipelineStatus(p.state).label.toLowerCase()})`]));
    chooser.value = String(pipelineId);
  }
  const rebuildChooser = memo(chooser);
  const fill = (entries) => rebuildChooser(entries, () => entries.map(([value, label]) => h("option", { value }, label)));

  let small = []; // { id, button, canvas, label }
  const rebuildTiles = memo(grid);
  function drawTiles() {
    rebuildTiles([pipeline.id, cameras.map((c) => [c.id, c.name])], () => {
      small = cameras.map((camera) => {
        const canvas = h("canvas", { width: 16, height: 9, "aria-hidden": "true" });
        const label = h("span", { class: "tile-state" });
        const tile = h(
          "button",
          {
            type: "button",
            class: "tile",
            "data-key": `t:${camera.id}`,
            onClick: () => {
              show(pipeline.id, camera.id);
              announce(`${camera.name} is shown large`);
            },
          },
          h("span", { class: "tile-picture" }, canvas, label),
          h("span", { class: "tile-name" }, camera.name),
        );
        return { id: camera.id, tile, canvas, label };
      });
      return small.map((s) => s.tile);
    });
    small.forEach(({ id, tile, canvas, label }) => {
      const camera = cameras.find((c) => c.id === id);
      const view = previewView({ state: pipeline.state, player: picture.state, offline: isOut(camera), waiting: isWaiting(camera), current: isCurrent() });
      tile.setAttribute("aria-pressed", String(id === cameraId));
      canvas.classList.toggle("covered", !view.picture);
      tile.classList.toggle("out", isOut(camera) && isCurrent() && pipeline.state === "RUNNING");
      const words = view.picture ? "" : view.title;
      setText(label, words);
    });
  }

  function paint() {
    if (document.hidden || pipeline?.state !== "RUNNING" || picture.state !== "live") return;
    const places = tiles(cameras.length);
    small.forEach(({ id, canvas }, i) => {
      const camera = cameras.find((c) => c.id === id) ?? {};
      if (!isOut(camera) && !isWaiting(camera)) draw(canvas, places[i]);
    });
  }

  // ---- Just seen

  const rebuildSeen = memo(justSeen);
  function drawSeen() {
    const names = new Map(cameras.map((c) => [c.id, c.name]));
    const rows = seen([pipeline], { min: slider.score() })
      .slice(0, 8)
      .map((s) => ({
        name: capital(s.class) + (s.count > 1 ? `, up to ${s.count}` : ""),
        camera: names.get(s.camera) ?? "Deleted camera",
        score: percent(s.score),
        when: s.inView ? "In view" : clock(s.first * 1000),
        inView: s.inView,
      }));
    const connection = pipeline.state === "RUNNING" ? feedState(pipeline.id) : null;
    const lost = connection?.state === "waiting" || connection?.state === "refused";
    rebuildSeen([rows, lost, connection?.state === "open"], () => [
      lost && h("p", { class: "quiet" }, "The connection is lost, so new objects are missing. Trying again."),
      rows.length === 0
        ? h("p", { class: "quiet" }, connection?.state === "open" ? "Nothing so far." : "Objects appear here while the pipeline runs.")
        : h(
            "ul",
            { class: "seen" },
            rows.map((r) =>
              h(
                "li",
                {},
                h("span", { class: "seen-name" }, r.name, " ", h("span", { class: "seen-score" }, r.score)),
                h("span", { class: r.inView ? "now" : "quiet" }, r.when),
                h("span", { class: "quiet" }, r.camera),
              ),
            ),
          ),
    ]);
  }

  // ---- How sure

  function createSlider() {
    let value = null; // whole percent, null until the pipeline is known
    let touchedAt = -Infinity;
    let sending = false;
    let waiting = null; // the score to send next
    let failed = false;
    const input = h("input", { type: "range", id: "how-sure", step: 1, max: 100, "aria-describedby": "how-sure-hint", onInput });
    const shown = h("span", { class: "amount" }); // not an output: the slider says its value itself
    const hint = h("p", { class: "hint", id: "how-sure-hint" });
    const element = h("div", { class: "slider" }, h("label", { for: "how-sure" }, "Show objects when at least ", shown, " sure"), input, hint);

    const lowest = () => lowestPercent(pipeline.threshold);

    function set(next) {
      value = Math.max(next, lowest());
      input.min = String(lowest());
      input.value = String(value);
      input.style.setProperty("--fill", `${lowest() < 100 ? ((value - lowest()) / (100 - lowest())) * 100 : 100}%`);
      input.setAttribute("aria-valuetext", `At least ${value}% sure`);
      shown.textContent = `${value}%`;
    }

    function onInput() {
      touchedAt = Date.now();
      set(Number(input.value));
      drawSeen();
      waiting = toScore(value, pipeline.threshold);
      send();
    }

    async function send() {
      if (sending) return;
      sending = true;
      const { id } = pipeline;
      while (waiting !== null && id === pipelineId) {
        const score = waiting;
        waiting = null;
        try {
          await api.setDisplay(id, score);
          failed = false;
        } catch {
          failed = true;
        }
        await new Promise((resolve) => setTimeout(resolve, 150)); // while dragging, not every step
      }
      waiting = null;
      sending = false;
      if (pipeline) words();
    }

    function words() {
      const text = failed
        ? "The picture could not be changed. Move the slider again."
        : `${lowest()}% is the lowest for this pipeline. The picture changes after a moment, for everyone who watches.`;
      setText(hint, text);
    }

    return {
      element,
      score: () => (value === null ? pipeline.threshold : toScore(value, pipeline.threshold)),
      reset: () => {
        if (pipeline?.id !== pipelineId) {
          value = null;
          failed = false;
        }
      },
      update() {
        element.hidden = pipeline.state !== "RUNNING";
        if (value === null || pipeline.state !== "RUNNING" || value < lowest()) set(lowest());
        input.disabled = lowest() >= 100;
        words();
      },
      // Somebody else can move it too.
      adopt(score) {
        if (!Number.isFinite(score) || sending || Date.now() - touchedAt < 3000) return;
        const next = Math.round(score * 100);
        if (next !== value) {
          set(next);
          drawSeen();
        }
        failed = false; // this is what the picture shows
        words();
      },
    };
  }

  // ---- Clocks

  addLayers();
  page.onLeave(subscribe(update));
  page.poll(async () => {
    if (pipeline?.state !== "RUNNING") return;
    const { id } = pipeline;
    const metrics = await api.metrics(id, page.signal);
    setRates(id, metrics.fps_per_camera);
    if (id === pipelineId) slider.adopt(metrics.display_min_score);
  }, 2000);
  const painter = setInterval(paint, 125);
  const ticker = setInterval(() => {
    if (document.hidden) {
      if (inBackground()) follow(null);
      return;
    }
    if (!pipeline) return;
    follow(pipeline);
    cameras = camerasNow();
    drawTiles();
    drawScreen();
    drawSeen();
  }, 500);
  page.onLeave(() => {
    clearInterval(painter);
    clearInterval(ticker);
    follow(null);
  });
}
