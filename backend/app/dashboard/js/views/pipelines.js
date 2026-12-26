import { h, memo } from "../dom.js";
import { pipelineControls } from "../pipeline-actions.js";
import { pipelineForm } from "../pipeline-form.js";
import { looksFor, sortPipelines } from "../status.js";
import { camerasOf, isCurrent, put, refresh, store, subscribe } from "../store.js";
import { button, empty, errorNote, loading, statusLabel } from "../widgets.js";

export default function pipelines(root, page) {
  const body = h("div", {}, loading("Loading pipelines"));
  const rebuild = memo(body);
  const controls = pipelineControls({ changed: (p) => put("pipelines", p), redraw: draw });
  const create = () => pipelineForm({ saved: (p) => put("pipelines", p), signal: page.signal });

  root.append(
    h("div", { class: "page-head" }, h("h1", { tabindex: "-1" }, "Pipelines"), button("Create pipeline", create, { kind: "primary", "data-key": "add" })),
    h("p", { class: "lead" }, "A pipeline watches one or more cameras and marks what it recognises."),
    body,
  );

  function draw() {
    if (!store.pipelines) {
      if (store.error) rebuild(["error", store.error.message], () => errorNote(store.error, { retry: refresh }));
      return;
    }
    const errors = [...controls.errors].map(([id, error]) => [id, error.message]);
    const names = store.cameras.map((c) => [c.id, c.name]);
    rebuild([store.pipelines, names, store.models, [...controls.busy], errors, isCurrent()], () =>
      store.pipelines.length === 0
        ? empty("No pipelines yet", "Create one, choose its cameras, and start it.")
        : h("ul", { class: "rows" }, sortPipelines(store.pipelines).map(row)),
    );
  }

  function row(pipeline) {
    const what = looksFor(store.models?.find((m) => m.id === pipeline.model_id));
    return h(
      "li",
      { class: "row" },
      h(
        "div",
        { class: "row-main" },
        h("h2", {}, h("a", { href: `#/pipelines/${pipeline.id}`, "data-key": `p:${pipeline.id}` }, pipeline.name)),
        h("p", {}, camerasOf(pipeline).map((c) => c.name).join(", ") || "No cameras"),
        what && h("p", { class: "quiet" }, `Looks for: ${what.charAt(0).toLowerCase()}${what.slice(1)}`),
        controls.reason(pipeline),
      ),
      statusLabel(controls.status(pipeline)),
      h("div", { class: "actions" }, controls.main(pipeline)),
    );
  }

  page.onLeave(subscribe(draw));
}
