import { api } from "../api.js";
import { h, memo, replace } from "../dom.js";
import { modelStatus } from "../status.js";
import { announce, button, confirmDialog, empty, errorNote, field, formDialog, loading, statusLabel } from "../widgets.js";

export default function models(root, page) {
  let list = null;
  const body = h("div", {}, loading("Asking Triton for the state of the models"));
  const rebuild = memo(body);
  const refresh = button("Check again", async () => {
    refresh.disabled = true;
    refresh.textContent = "Checking";
    await poll.now();
    refresh.disabled = false;
    refresh.textContent = "Check again";
    refresh.focus();
  });
  root.append(
    h(
      "div",
      { class: "page-head" },
      h("h1", { tabindex: "-1" }, "Models"),
      refresh,
      button("Register model", register, { kind: "primary", "data-key": "add" }),
    ),
    body,
  );

  // Slowly: each time Triton is asked, and without it that takes seconds.
  const poll = page.poll(async () => {
    try {
      list = await api.models(page.signal);
      draw();
    } catch (error) {
      if (page.signal.aborted || (list && error.code === "network")) return;
      list = null;
      rebuild(["error", error.message], () => errorNote(error, { retry: () => poll.now() }));
    }
  }, 30000);

  function draw() {
    if (!list) return;
    rebuild(list, () =>
      list.length === 0
        ? empty("No models yet", "Register a model that Triton offers. Pipelines use it to detect objects.")
        : h("ul", { class: "rows" }, list.map(row)),
    );
  }

  function row(model) {
    const status = modelStatus(model.status);
    return h(
      "li",
      { class: "row" },
      h(
        "div",
        { class: "row-main" },
        h("h2", { class: "row-title" }, model.name),
        h("p", { class: "quiet" }, `${model.triton_model_name}, version ${model.triton_model_version}, input ${model.input_shape ?? "640x640"}`),
        status.reason && h("p", { class: "reason" }, status.reason),
      ),
      statusLabel(status),
      h(
        "div",
        { class: "actions" },
        button("Delete", () => remove(model), {
          kind: "quiet-danger",
          "data-key": `m:${model.id}:delete`,
          "aria-label": `Delete ${model.name}`,
        }),
      ),
    );
  }

  function remove(model) {
    confirmDialog({
      title: `Delete ${model.name}?`,
      text: "The files in Triton stay. Pipelines that use the model cannot start until you choose another one.",
      label: "Delete model",
      busyLabel: "Deleting",
      async action() {
        await api.deleteModel(model.id);
        list = list?.filter((m) => m.id !== model.id) ?? null;
        draw();
        announce(`${model.name} is deleted`);
      },
    });
  }

  function register() {
    const offer = h("select", { required: true, disabled: true }, h("option", { value: "" }, "Asking Triton"));
    const state = h("div", {});
    const name = h("input", { type: "text", required: true, maxlength: 100, autocomplete: "off" });
    const version = h("input", { type: "text", inputmode: "numeric", required: true, pattern: "[1-9][0-9]{0,17}", title: "Version must be a whole number from 1.", value: "1" });
    const labels = h("input", { type: "text", maxlength: 255, autocomplete: "off", spellcheck: "false" });
    const shape = h("input", { type: "text", pattern: "[1-9][0-9]{0,4}x[1-9][0-9]{0,4}", title: "Input size must look like 640x640.", placeholder: "640x640", autocomplete: "off" });
    const parser = h("input", { type: "text", pattern: "[a-z0-9_\\-]{1,50}", title: "Output format must be small letters and numbers.", value: "yolox", autocomplete: "off", spellcheck: "false" });
    let suggested = "";
    offer.addEventListener("change", () => {
      if (name.value === suggested) name.value = suggested = offer.value;
    });

    async function ask() {
      replace(state);
      offer.disabled = true;
      replace(offer, h("option", { value: "" }, "Asking Triton"));
      try {
        const names = await api.tritonModels(page.signal);
        const known = new Set((list ?? []).map((m) => m.triton_model_name));
        replace(
          offer,
          h("option", { value: "" }, names.length > 0 ? "Choose a model" : "Triton has no models"),
          names.map((n) => h("option", { value: n }, known.has(n) ? `${n} (registered already)` : n)),
        );
        offer.disabled = names.length === 0;
        if (names.length === 0) {
          replace(state, h("p", { class: "note" }, "Put a model in infra/triton/model_repo and restart Triton. docs/MODEL_ONBOARDING.md shows how."));
        } else offer.focus();
      } catch (error) {
        if (page.signal.aborted) return;
        replace(offer, h("option", { value: "" }, "Not known"));
        replace(state, errorNote(error, { retry: ask }));
      }
    }

    formDialog({
      title: "Register model",
      content: [
        field("triton_model_name", "Model in Triton", offer),
        state,
        field("name", "Name", name, "How it is called in Nightglass."),
        h(
          "details",
          {},
          h("summary", {}, "More settings"),
          field("triton_model_version", "Version", version),
          field("labels_file", "Labels file", labels, "A file in infra/labels. Empty: the 80 COCO classes."),
          field("input_shape", "Input size", shape, "Height x width. Empty: 640x640."),
          field("parser_type", "Output format", parser, "Nightglass reads the output of YOLOX models."),
        ),
      ],
      submitLabel: "Register model",
      busyLabel: "Registering",
      async submit() {
        const saved = await api.createModel({
          name: name.value.trim(),
          triton_model_name: offer.value,
          triton_model_version: version.value.trim(),
          labels_file: labels.value.trim() || null,
          input_shape: shape.value.trim() || null,
          parser_type: parser.value.trim() || null,
        });
        list = [...(list ?? []), saved];
        draw();
        announce(`${saved.name} is registered`);
      },
    });
    ask();
  }
}
