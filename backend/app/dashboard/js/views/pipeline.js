import { api } from "../api.js";
import { h, memo, replace, setText } from "../dom.js";
import { cameraNow } from "../feed.js";
import { number, percent } from "../format.js";
import { measures } from "../measures.js";
import { pipelineControls } from "../pipeline-actions.js";
import { pipelineForm } from "../pipeline-form.js";
import { cameraHelp, cameraStatus, looksFor } from "../status.js";
import { camerasOf, drop, isCurrent, pipelineById, put, refresh, store, subscribe } from "../store.js";
import { announce, button, empty, errorNote, loading, objectNames, statusLabel } from "../widgets.js";

// The settings and measurements of one pipeline. Its picture is on the live page.
export default function pipelinePage(root, page) {
  const [id] = page.params;
  let pipeline = null;
  let metrics = null;

  const title = h("h1", { tabindex: "-1" }, "Pipeline");
  const state = h("div", { class: "live-line" });
  const actions = h("div", { class: "actions" });
  const problem = h("div", {});
  const body = h("div", {}, loading("Loading the pipeline"));
  root.append(h("p", { class: "back" }, h("a", { href: "#/pipelines" }, "All pipelines")), h("div", { class: "page-head" }, h("div", {}, title, state), actions), problem, body);

  const settings = h("dl", { class: "facts" });
  const measured = h("dl", { class: "facts" });
  const cameraBox = h("div", {});
  const address = h("code", {});
  const copy = button("Copy address", async () => {
    try {
      await navigator.clipboard.writeText(address.textContent);
      announce("The address is copied");
      copy.textContent = "Copied";
    } catch {
      getSelection().selectAllChildren(address);
      copy.textContent = "Selected, press Ctrl+C";
    }
    setTimeout(() => {
      copy.textContent = "Copy address";
    }, 2500);
  });
  const panel = (name, ...content) => h("section", { class: "panel" }, h("h2", {}, name), content);
  const layout = h(
    "div",
    { class: "panels" },
    panel("Cameras", cameraBox),
    panel("Settings", settings),
    panel("Right now", measured),
    panel("In a video player", h("p", { class: "quiet" }, "Open this address on this computer, for example in VLC."), h("p", {}, address), copy),
  );

  const controls = pipelineControls({
    changed: (p) => put("pipelines", p),
    removed: (p) => {
      drop("pipelines", p.id);
      page.go("#/pipelines");
    },
    redraw: draw,
    edit: () => pipelineForm({ pipeline, signal: page.signal, saved: (p) => put("pipelines", p) }),
  });
  const rebuildActions = memo(actions);
  const rebuildState = memo(state);
  const rebuildProblem = memo(problem);
  const rebuildSettings = memo(settings);
  const rebuildMeasured = memo(measured);
  const rebuildCameras = memo(cameraBox);
  const rebuildBody = memo(body);
  const facts = (values) => values.map(([name, value]) => h("div", {}, h("dt", {}, name), h("dd", {}, value?.text ? objectNames(value, "looks") : value)));

  function draw() {
    if (page.signal.aborted) return; // a button that rested, or an answer after the page was left
    if (!store.pipelines) {
      if (store.error) rebuildBody(["error", store.error.message], () => errorNote(store.error, { retry: refresh }));
      return;
    }
    pipeline = pipelineById(id);
    if (!pipeline) {
      for (const box of [state, actions, problem]) replace(box);
      rebuildBody("gone", () => empty("This pipeline does not exist", "It may have been deleted."));
      return;
    }
    rebuildBody("page", () => layout);
    setText(title, pipeline.name);
    page.title(pipeline.name);
    const running = pipeline.state === "RUNNING";
    const now = running && isCurrent() ? metrics : null;
    rebuildState([controls.status(pipeline)], () => [statusLabel(controls.status(pipeline)), h("a", { href: `#/live/${id}`, "data-key": `live:${id}` }, "Watch live")]);
    rebuildActions([pipeline, controls.signature()], () => [controls.main(pipeline, "primary"), controls.others(pipeline)]);
    rebuildProblem([pipeline.state, pipeline.last_error, pipeline.missing, store.cameras?.map((c) => c.name), controls.signature()], () => controls.note(pipeline));

    const model = store.models?.find((m) => m.id === pipeline.model_id);
    const values = [
      ["Looks for", looksFor(model) ?? "Not known now"],
      ["Model", model?.name ?? "Not known now"],
      ["Reports objects from", `${percent(pipeline.threshold)} sure`],
      ["Follows objects", pipeline.tracker_enabled ? "Yes" : "No"],
      ["Picture", `${pipeline.width} x ${pipeline.height}`],
    ];
    rebuildSettings(values, () => facts(values));

    const measuredNow = measures(now);
    rebuildMeasured(measuredNow, () => facts(measuredNow));

    const cameras = camerasOf(pipeline).map(cameraNow).map((c) => ({
      name: c.name,
      ...cameraStatus(c, isCurrent()),
      wrong: isCurrent() && c.enabled && c.status === "offline" ? cameraHelp(c.status_reason).wrong : null,
      fps: now?.fps_per_camera?.[c.id],
    }));
    rebuildCameras(cameras, () =>
      cameras.length === 0
        ? h("p", { class: "quiet" }, "None. Edit the pipeline to choose some.")
        : h(
            "ul",
            { class: "plain" },
            cameras.map((c) =>
              h("li", {}, h("span", {}, c.name), statusLabel(c), (c.wrong || c.fps !== undefined) && h("p", { class: "quiet" }, c.wrong ?? `${number(c.fps, 1)} pictures per second`)),
            ),
          ),
    );
    setText(address, `rtsp://${location.hostname}:${pipeline.output_rtsp_port}/live`);
  }

  page.onLeave(subscribe(draw));
  page.poll(async () => {
    metrics = pipeline?.state === "RUNNING" ? await api.metrics(id, page.signal).catch(() => null) : null;
    if (!page.signal.aborted) draw();
  }, 2000);
}
