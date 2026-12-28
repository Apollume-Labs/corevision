import { api } from "../api.js";
import { h, memo } from "../dom.js";
import { nextStep } from "../first-steps.js";
import { count } from "../format.js";
import { icon } from "../icons.js";
import { copyOf, pictureOfKind } from "../pictures.js";
import { looksFor, modelStatus, pipelineStatus } from "../status.js";
import { drop, isCurrent, readModels, store, subscribe } from "../store.js";
import { announce, bar, button, confirmDialog, empty, errorNote, loading, nextNote, objectNames, setDisabled, statusLabel } from "../widgets.js";

export default function models(root, page) {
  const body = h("div", { class: "split-main" }, loading("Asking Triton for the state of the models"));
  const detail = h("aside", { class: "detail", "aria-label": "The chosen model", hidden: true });
  const split = h("div", { class: "split" }, body, detail);
  let chosen = null; // id
  const next = h("div", {});
  const rebuild = memo(body);
  const rebuildDetail = memo(detail);
  const rebuildNext = memo(next);
  const refresh = button("Check again", async () => {
    setDisabled(refresh, true);
    refresh.textContent = "Checking";
    await poll.now();
    setDisabled(refresh, false);
    refresh.textContent = "Check again";
  });
  root.append(
    bar(
      h("h1", { tabindex: "-1" }, "Models"),
      h("p", { class: "quiet" }, "A model decides what CoreVision can see. Triton, the detection server, runs it."),
      refresh,
      h("a", { class: "button primary", href: "#/models/add", "data-key": "add" }, icon("plus", 16, 2.2), "Add a model"),
    ),
    h("div", { class: "simple above" }, next),
    split,
  );

  // Slowly: each time Triton is asked, and without it that takes seconds.
  const poll = page.poll(async () => {
    try {
      await readModels({ force: true });
      draw();
    } catch (error) {
      if (page.signal.aborted || (store.models && error.code === "network")) return;
      rebuild(["error", error.message], () => errorNote(error, { retry: () => poll.now() }));
    }
  }, 30000);

  function draw() {
    const list = store.models;
    if (!list) return;
    const step = list.length > 0 ? nextStep(store) : null;
    rebuildNext(step, () => step && nextNote(step));
    const model = list.find((m) => m.id === chosen) ?? list[0] ?? null;
    split.classList.toggle("with-detail", model !== null);
    detail.hidden = model === null;
    rebuild([list, model?.id, isCurrent(), usedBy()], () =>
      list.length === 0
        ? empty("No models yet", "Add a model that Triton offers. Scenarios use it to see objects.", h("a", { class: "button primary", href: "#/models/add" }, "Add a model"))
        : h(
            "table",
            { class: "models" },
            h("caption", { class: "visually-hidden" }, "Models"),
            h("thead", {}, h("tr", {}, ["Model", "Can see", "Used by", "State"].map((t) => h("th", { scope: "col" }, t)))),
            h("tbody", {}, list.map((m) => row(m, m === model))),
          ),
    );
    if (model) rebuildDetail([model, isCurrent(), usedBy()], () => about(model));
  }

  // The scenarios of each model.
  const usedBy = () => (store.pipelines ?? []).map((p) => [p.model_id, p.id, p.name]);
  const usersOf = (model) => (store.pipelines ?? []).filter((p) => p.model_id === model.id);

  function row(model, isChosen) {
    const picture = (model.classes ?? []).map(pictureOfKind).find(Boolean);
    const choose = () => {
      chosen = model.id;
      draw();
    };
    return h(
      "tr",
      { class: isChosen ? "chosen" : null, onClick: choose },
      h("td", {}, h("button", { type: "button", class: "event-name", "aria-pressed": String(isChosen), "data-key": `m:${model.id}` }, h("span", { class: "event-cut" }, picture ? copyOf(picture) : icon("model", 18)), model.name)),
      h("td", {}, model.classes ? count(model.classes.length, "kind") : "Not known now"),
      h("td", {}, count(usersOf(model).length, "scenario")),
      h("td", {}, statusLabel(modelStatus(model.status, isCurrent()))),
    );
  }

  function about(model) {
    const status = modelStatus(model.status, isCurrent());
    const pictures = (model.classes ?? []).filter(pictureOfKind).slice(0, 4);
    const users = usersOf(model);
    return [
      h("div", { class: "object-name" }, h("h2", {}, model.name), statusLabel(status)),
      status.reason && h("p", { class: "reason" }, status.reason),
      pictures.length > 0 && h("div", { class: "kind-pictures" }, pictures.map((name) => h("figure", {}, copyOf(pictureOfKind(name)), h("figcaption", {}, name)))),
      objectNames(looksFor(model), `looks:${model.id}`, "Looks for: "),
      h("h3", {}, "How it is loaded"),
      h(
        "dl",
        { class: "facts" },
        [
          ["Folder", model.triton_model_name],
          ["Version", model.triton_model_version],
          ["Picture size", model.input_shape ?? "640x640"],
          ["Names", model.labels_file ?? "80 of COCO"],
          ["Output format", model.parser_type ?? "yolox"],
        ].map(([term, value]) => h("div", {}, h("dt", {}, term), h("dd", { class: "code" }, value))),
      ),
      h("h3", {}, "Where it works"),
      users.length === 0 ? h("p", { class: "quiet" }, "No scenario uses it.") : h("ul", { class: "plain" }, users.map((p) => h("li", {}, h("a", { href: `#/live/${p.id}`, "data-key": `m:${model.id}:p${p.id}` }, p.name), statusLabel(pipelineStatus(p.state, isCurrent()))))),
      h("div", { class: "actions" }, button("Delete", () => remove(model), { "data-key": `m:${model.id}:delete`, "aria-label": `Delete ${model.name}` })),
    ];
  }

  function remove(model) {
    confirmDialog({
      title: `Delete ${model.name}?`,
      text: "The files in Triton stay. Scenarios that use the model cannot start until you choose another one.",
      label: "Delete model",
      busyLabel: "Deleting",
      async action() {
        await api.deleteModel(model.id);
        drop("models", model.id);
        announce(`${model.name} is deleted`);
      },
    });
  }

  page.onLeave(subscribe(draw)); // draws at once
}
