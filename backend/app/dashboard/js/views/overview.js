import { h, memo, setText } from "../dom.js";
import { cameraNow, hasEvents, inBackground, isSilent, keyOf, measured } from "../feed.js";
import { count, duration } from "../format.js";
import { icon, mark, openMark, svg } from "../icons.js";
import { switchLook } from "../look.js";
import { copyOf, createPictures, lastPicture } from "../pictures.js";
import { pipelineControls } from "../pipeline-actions.js";
import { readMeasured } from "../read-measured.js";
import { countInView, scenarioState } from "../scenario.js";
import { ACTIVE } from "../status.js";
import { camerasOf, isCurrent, put, readModels, refresh, store, subscribe } from "../store.js";
import { bar, button, errorNote, loading, statusLabel } from "../widgets.js";

// All scenarios at once, each with its picture.
export default function overview(root, page) {
  const title = h("h1", { tabindex: "-1" }, "Overview");
  const line = h("p", { class: "quiet" });
  const alert = h("span", {});
  const pictures = createPictures(root, () => draw());
  const head = bar(
    title,
    line,
    button(icon("sun"), switchLook, { kind: "bare square", "aria-label": "Light or dark" }),
    pictures.play,
    alert,
    h("a", { class: "button primary", href: "#/new" }, icon("plus", 16, 2.2), "New scenario"),
  );
  const body = h("div", { class: "fill" }, loading("Loading"));
  root.append(head, body);
  const rebuildAlert = memo(alert);
  const rebuild = memo(body);
  const controls = pipelineControls({ changed: (p) => put("pipelines", p), redraw: draw });
  let tiles = []; // { id, canvas }

  // The one that needs somebody first, then what runs, then the rest. The first one is large.
  const order = (all) => {
    const place = ({ state, pipeline }) => (pipeline.state === "RUNNING" && !state.needsYou ? 0 : state.needsYou ? 1 : ACTIVE.has(pipeline.state) ? 2 : 3);
    return all.sort((a, b) => place(a) - place(b) || b.pipeline.camera_ids.length - a.pipeline.camera_ids.length || a.pipeline.name.localeCompare(b.pipeline.name));
  };

  const usable = (pipeline, camera) => {
    const now = cameraNow(camera);
    return now.status !== "offline" && now.status !== "connecting" && !isSilent(pipeline.id, camera.id);
  };
  // The first camera that sends a picture stands for all of them.
  const shownCamera = (pipeline) => {
    const index = camerasOf(pipeline).findIndex((camera) => usable(pipeline, camera));
    return index < 0 ? 0 : index;
  };

  function words(running, wrong, playing) {
    if (wrong.length > 0) {
      return [
        wrong.length === 1 ? `${wrong[0].pipeline.name} needs you` : `${wrong.length} scenarios need you`,
        running.length > 0 ? `${count(running.length, "other scenario")} ${running.length === 1 ? "runs" : "run"} normally.` : "No other scenario runs.",
      ];
    }
    if (!isCurrent()) return ["Overview", "CoreVision cannot read the state now."];
    const all = store.pipelines.length;
    if (running.length === 0) return ["Nothing is running", "Start a scenario to see its cameras."];
    return [running.length === all ? (all === 1 ? `${running[0].pipeline.name} is running` : `All ${all} scenarios are running`) : `${running.length} of ${count(all, "scenario")} ${running.length === 1 ? "is" : "are"} running`, playing ? "Everything that runs has a picture." : "The pictures are coming."];
  }

  function draw() {
    if (page.signal.aborted) return;
    if (!store.pipelines) {
      if (store.error) rebuild(["error", store.error.message], () => errorNote(store.error, { retry: refresh }));
      return;
    }
    head.hidden = store.pipelines.length === 0;
    if (store.pipelines.length === 0) {
      if (!store.models) readModels();
      pictures.follow([]);
      tiles = [];
      rebuild(["first", store.cameras.length, store.models], firstStart);
      return;
    }
    const all = order(store.pipelines.map((pipeline) => ({ pipeline, state: scenarioState(pipeline) })));
    const wrong = all.filter(({ state }) => state.needsYou);
    const running = all.filter(({ pipeline, state }) => pipeline.state === "RUNNING" && !state.needsYou && isCurrent());
    rebuildAlert(wrong.slice(0, 1).map(({ pipeline }) => pipeline.id), () => wrong.length > 0 && h("a", { class: "button", href: `#/live/${wrong[0].pipeline.id}`, "data-key": "problem" }, "See the problem"));
    pictures.follow(all.map(({ pipeline }) => pipeline));

    const shown = all.map(({ pipeline, state }) => ({
      pipeline,
      state,
      playing: pipeline.state === "RUNNING" && pictures.state(pipeline.id) === "live" && state.out.length < pipeline.camera_ids.length,
      kept: camerasOf(pipeline).some((c) => lastPicture(c.id)),
    }));
    const [heading, below] = words(running, wrong, shown.every(({ pipeline, playing }) => playing || pipeline.state !== "RUNNING"));
    setText(title, heading);
    setText(line, below);
    rebuild([shown.map(({ pipeline, ...rest }) => [pipeline.id, pipeline.name, pipeline.state, pipeline.camera_ids, pipeline.missing, rest]), controls.signature(), isCurrent()], () => {
      tiles = [];
      return h("div", { class: `mosaic ${shown.length === 1 ? "one" : ""}` }, shown.map((each, i) => tile(each, i === 0)));
    });
    tick();
    paint();
  }

  function tile({ pipeline, state, playing, kept }, large) {
    const { id, name } = pipeline;
    const canvas = playing ? h("canvas", { "aria-hidden": "true" }) : null;
    const old = !playing && kept ? copyOf(lastPicture(camerasOf(pipeline).find((c) => lastPicture(c.id)).id)) : null;
    const number = h("b", {});
    const inView = h("div", { class: "tile-count", hidden: true }, number, h("span", {}, "in view"));
    const since = h("span", {});
    const failed = pipeline.state === "ERROR" || pipeline.missing.length > 0;
    tiles.push({ pipeline, canvas, number, inView, since });
    return h(
      "section",
      { class: `tile onpic ${large ? "large" : ""} ${state.needsYou ? "bad" : playing ? "live" : "still"}`, "aria-label": name },
      canvas ?? old ?? h("div", { class: "no-picture" }, (large || !state.needsYou) && mark(state.tone, 92)),
      state.needsYou && !large && h("div", { class: "tile-problem" }, openMark()),
      h("div", { class: "tile-shade" }),
      h("a", { class: "tile-link", href: `#/live/${id}`, "aria-label": `Open ${name}`, "data-key": `p:${id}` }),
      h(
        "div",
        { class: "tile-words" },
        h("div", { class: "tile-name" }, h("h2", {}, name), h("p", { class: "tile-line" }, mark(controls.status(pipeline).tone === "busy" ? "busy" : state.tone, 15), h("span", {}, busyOr(pipeline, state), since)), failed && h("div", { class: "tile-reason" }, controls.reason(pipeline))),
        inView,
        (state.out.length > 0 || pipeline.state !== "RUNNING") &&
          h(
            "div",
            { class: "tile-action" },
            state.out.length > 0 ? h("a", { class: "button", href: "#/cameras" }, "Check camera") : controls.main(pipeline),
          ),
      ),
    );
  }
  const busyOr = (pipeline, state) => {
    const { tone, label } = controls.status(pipeline);
    return tone === "busy" ? label : state.needsYou || pipeline.state !== "RUNNING" ? state.label : count(pipeline.camera_ids.length, "camera");
  };

  function tick() {
    for (const { pipeline, number, inView, since } of tiles) {
      const n = countInView(pipeline);
      inView.hidden = n === null || !hasEvents(pipeline.id);
      setText(number, String(n ?? ""));
      const seconds = isCurrent() && pipeline.state === "RUNNING" ? measured(pipeline.id)?.pipeline_uptime_seconds : null;
      setText(since, Number.isFinite(seconds) && !scenarioState(pipeline).needsYou ? `, running for ${duration(seconds)}` : "");
    }
  }

  function paint() {
    if (document.hidden) return;
    for (const { pipeline, canvas } of tiles) if (canvas) pictures.draw(pipeline, shownCamera(pipeline), canvas);
  }

  function firstStart() {
    const cameras = store.cameras.length;
    const models = store.models?.length ?? null;
    const step = (n, name, text, tone, label, href, open) =>
      h("li", { class: open ? "" : "later" }, h("h2", {}, open ? h("a", { href }, `${n}. ${name}`) : `${n}. ${name}`), h("p", { class: "quiet" }, text), statusLabel({ tone, label }));
    const next = cameras === 0 ? ["Add your first camera", "#/cameras"] : models === 0 ? ["Add a model", "#/models/add"] : ["Create the scenario", "#/new"];
    return h(
      "div",
      { class: "first" },
      h(
        "div",
        { class: "first-words" },
        h("div", {}, h("h1", { tabindex: "-1" }, "What should it look for?"), h("p", {}, "Connect a camera, choose a model, and start. CoreVision marks what it sees."), h("div", { class: "actions" }, h("a", { class: "button primary large", href: next[1], "data-key": "next" }, next[0]))),
        svg("svg", { viewBox: "-2 -2 104 104", "aria-hidden": "true" }, svg("path", { d: "M100 0H0V100H100V72H82V82H18V18H82V28H100Z" }), svg("path", { class: "core", d: "M36 36H64V64H36Z" })),
      ),
      h(
        "ol",
        { class: "first-steps" },
        step(1, "Camera", "Any camera with an RTSP address.", cameras > 0 ? "ok" : "idle", cameras > 0 ? `${cameras} added` : "None yet", "#/cameras", true),
        step(2, "Model", "It decides what CoreVision can see.", models ? "ok" : "idle", models === null ? "Not known now" : models > 0 ? `${models} added` : "None yet", models ? "#/models" : "#/models/add", true),
        step(3, "Scenario", "Puts a camera and a model together, and starts.", "idle", cameras > 0 && models ? "Ready for you" : "After the camera and the model", "#/new", cameras > 0 && models > 0),
      ),
    );
  }

  page.onLeave(subscribe(draw));
  page.poll(async () => {
    await readMeasured(page.signal);
    if (!page.signal.aborted) tick();
  }, 2000);
  const painter = setInterval(paint, 100);
  const ticker = setInterval(() => {
    if (document.hidden) {
      if (inBackground()) pictures.follow([]);
      return;
    }
    draw();
    pictures.keep((store.pipelines ?? []).filter((p) => p.state === "RUNNING"), usable, (p, camera, track) => keyOf(p.id, camera, track));
  }, 1000);
  page.onLeave(() => {
    clearInterval(painter);
    clearInterval(ticker);
    pictures.stop();
  });
}
