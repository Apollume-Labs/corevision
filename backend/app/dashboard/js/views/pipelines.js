import { api } from "../api.js";
import { h, memo } from "../dom.js";
import { count } from "../format.js";
import { pipelineControls } from "../pipeline-actions.js";
import { pipelineForm } from "../pipeline-form.js";
import { pipelineStatus, sortPipelines } from "../status.js";
import { button, empty, errorNote, loading, statusLabel } from "../widgets.js";

export default function pipelines(root, page) {
  let list = null;
  const body = h("div", {}, loading("Loading pipelines"));
  const rebuild = memo(body);
  const form = (pipeline) => pipelineForm({ pipeline, saved: put, signal: page.signal });
  const controls = pipelineControls({
    changed: put,
    removed(pipeline) {
      list = list?.filter((p) => p.id !== pipeline.id) ?? null;
      draw();
    },
    redraw(done) {
      draw();
      if (done) poll.now();
    },
    edit: form,
  });

  root.append(
    h(
      "div",
      { class: "page-head" },
      h("h1", { tabindex: "-1" }, "Pipelines"),
      button("Create pipeline", () => form(null), { kind: "primary", "data-key": "add" }),
    ),
    body,
  );

  const poll = page.poll(async () => {
    try {
      list = await api.pipelines(page.signal);
      draw();
    } catch (error) {
      if (page.signal.aborted || (list && error.code === "network")) return;
      list = null;
      rebuild(["error", error.message], () => errorNote(error, { retry: () => poll.now() }));
    }
  }, 2000);

  function put(pipeline) {
    if (!list) return;
    const at = list.findIndex((p) => p.id === pipeline.id);
    if (at < 0) list.push(pipeline);
    else list[at] = pipeline;
    draw();
  }

  function draw() {
    if (!list) return;
    const errors = [...controls.errors].map(([id, error]) => [id, error.message]);
    rebuild([list, [...controls.busy], errors], () =>
      list.length === 0
        ? empty("No pipelines yet", "A pipeline runs one model on one or more cameras and shows the result live.")
        : h("ul", { class: "rows" }, sortPipelines(list).map(row)),
    );
  }

  function row(pipeline) {
    const doing = controls.busy.get(pipeline.id);
    const error = controls.errors.get(pipeline.id);
    return h(
      "li",
      { class: "row" },
      h(
        "div",
        { class: "row-main" },
        h("h2", { class: "row-title" }, h("a", { href: `#/pipelines/${pipeline.id}`, "data-key": `p:${pipeline.id}` }, pipeline.name)),
        h("p", { class: "quiet" }, `${count(pipeline.camera_ids.length, "camera")}, minimum score ${pipeline.threshold}, preview port ${pipeline.output_rtsp_port}`),
        pipeline.state === "ERROR" && h("p", { class: "reason" }, pipeline.last_error ?? "No reason was given."),
        pipeline.missing.length > 0 && h("p", { class: "reason" }, `Deleted: ${pipeline.missing.join(", ")}. Edit the pipeline to choose others.`),
      ),
      statusLabel(doing ? { tone: "busy", label: doing } : pipelineStatus(pipeline.state)),
      h("div", { class: "actions" }, controls.buttons(pipeline)),
      // After a failed start the reason is in last_error already.
      error && !(pipeline.state === "ERROR" && pipeline.last_error === error.message) && errorNote(error),
    );
  }
}
