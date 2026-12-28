import { api } from "../api.js";
import { h, memo, replace } from "../dom.js";
import { describe } from "../errors.js";
import { count } from "../format.js";
import { icon, mark } from "../icons.js";
import { put, readModels, store } from "../store.js";
import { announce, errorNote, field, form, statusLabel } from "../widgets.js";

// Adds a model in three parts: which one, what it can see, and what it is called.
export default function addModel(root, page) {
  const offer = h("select", { required: true, disabled: true }, h("option", { value: "" }, "Asking Triton"));
  const state = h("div", {});
  const name = h("input", { type: "text", required: true, maxlength: 100, autocomplete: "off" });
  const version = h("input", { type: "text", inputmode: "numeric", required: true, pattern: "[1-9][0-9]{0,17}", title: "Version must be a whole number from 1.", value: "1" });
  const labels = h("input", { type: "text", class: "code", maxlength: 255, autocomplete: "off", spellcheck: "false", placeholder: "labels.txt" });
  const shape = h("input", { type: "text", pattern: "[1-9][0-9]{0,4}x[1-9][0-9]{0,4}", title: "Picture size must look like 640x640.", placeholder: "640x640", autocomplete: "off" });
  const parser = h("input", { type: "text", pattern: "[a-z0-9_\\-]{1,50}", title: "Output format must be small letters and numbers.", value: "yolox", autocomplete: "off", spellcheck: "false" });
  const found = h("div", { class: "check-box", role: "status" });
  const kinds = h("div", { class: "class-box" });
  const rebuildFound = memo(found);
  const rebuildKinds = memo(kinds);
  let suggested = "";
  let asked = 0;
  let timer = null;

  offer.addEventListener("change", () => {
    if (name.value === suggested) name.value = suggested = offer.value;
    check();
  });
  const later = () => {
    clearTimeout(timer);
    timer = setTimeout(check, 500);
  };
  labels.addEventListener("input", later);
  version.addEventListener("input", later);
  page.onLeave(() => clearTimeout(timer));

  const line = (tone, label) => statusLabel({ tone, label });

  async function check() {
    const mine = (asked += 1);
    rebuildKinds(null, () => null);
    if (!offer.value) {
      rebuildFound("nothing", () => h("p", { class: "quiet" }, "Choose a folder first. Then CoreVision looks into the model."));
      return;
    }
    rebuildFound("asking", () => line("busy", "Looking into the model"));
    let answer;
    try {
      answer = await api.checkModel({ triton_model_name: offer.value, triton_model_version: version.value.trim(), labels_file: labels.value.trim() || null }, page.signal);
    } catch (error) {
      if (mine === asked && !page.signal.aborted) rebuildFound(["error", error.message], () => h("p", { class: "reason" }, Object.values(describe(error).fields)[0] ?? describe(error).message));
      return;
    }
    if (mine !== asked) return;
    const { status, model_classes: inModel, classes: names, matches } = answer;
    rebuildFound(answer, () => [
      status === "available" ? line("ok", "The detection has loaded it") : line("bad", status === "missing" ? "Triton does not have this version" : "Triton could not load it"),
      inModel === null ? line("idle", "The model does not say how many kinds it can see") : line("ok", `The model can see ${count(inModel, "kind")} of objects`),
      names === null ? line("bad", labels.value.trim() ? "The names file cannot be read now. Check its name." : "The names cannot be read now") : line(matches === false ? "bad" : "ok", `The list has ${count(names.length, "name")}`),
      matches === false && h("p", { class: "reason" }, "The two numbers must be the same. Otherwise objects would get wrong names. Choose the names file that belongs to this model."),
    ]);
    rebuildKinds(names, () =>
      names === null
        ? null
        : h("table", { class: "classes" }, h("caption", { class: "visually-hidden" }, "What the model can see"), h("thead", {}, h("tr", {}, h("th", { scope: "col" }, "Number"), h("th", { scope: "col" }, "Name"))), h("tbody", {}, names.map((text, i) => h("tr", {}, h("td", { class: "code" }, String(i)), h("td", {}, text))))),
    );
  }

  async function ask() {
    replace(state);
    offer.disabled = true;
    replace(offer, h("option", { value: "" }, "Asking Triton"));
    try {
      const [names] = await Promise.all([api.tritonModels(page.signal), store.models ? null : readModels()]);
      const known = new Set((store.models ?? []).map((m) => m.triton_model_name));
      replace(offer, h("option", { value: "" }, names.length > 0 ? "Choose a folder" : "Triton has no models"), names.map((n) => h("option", { value: n }, known.has(n) ? `${n} (added already)` : n)));
      offer.disabled = names.length === 0;
      if (names.length === 0) replace(state, h("p", { class: "note" }, "Put a model in infra/triton/model_repo and restart Triton. docs/MODEL_ONBOARDING.md shows how."));
      else offer.focus();
    } catch (error) {
      if (page.signal.aborted) return;
      replace(offer, h("option", { value: "" }, "Not known"));
      replace(state, errorNote(error, { retry: ask }));
    }
  }

  const part = (n, title, text, ...content) => h("section", { class: "step" }, h("div", { class: "step-head" }, mark("ok", 18), h("h2", {}, `${n}. ${title}`), h("p", { class: "quiet" }, text)), content);
  let saved = null;
  root.append(
    form({
      content: null,
      submitLabel: "Add model",
      busyLabel: "Adding",
      layout: ({ send, problem }) => [
        h("div", { class: "bar" }, h("div", { class: "bar-title" }, h("h1", { tabindex: "-1" }, "Add a model"), h("p", { class: "quiet" }, "A model decides what CoreVision can see.")), h("div", { class: "actions" }, h("a", { class: "button", href: "#/models" }, "Cancel"), send)),
        h("div", { class: "simple above" }, problem),
        h(
          "div",
          { class: "steps" },
          part(
            1,
            "The model",
            "A folder in infra/triton/model_repo.",
            field("triton_model_name", "Folder", offer),
            state,
            field("name", "Name", name, "How it is called in CoreVision."),
            h("details", { class: "more-settings" }, h("summary", {}, "More settings"), field("triton_model_version", "Version", version), field("input_shape", "Picture size", shape, "Height x width. Empty: 640x640."), field("parser_type", "Output format", parser, "CoreVision reads the output of YOLOX models.")),
          ),
          part(2, "What it can see", "The names, in the order of the training.", field("labels_file", "Names file", labels, "A file in infra/labels. Empty: the 80 everyday kinds of COCO."), kinds),
          part(3, "What the check found", "Before the model is used.", found, h("p", { class: "quiet hinted" }, icon("model", 16), "Your model stays on this computer.")),
        ),
      ],
      async submit() {
        saved = await api.createModel({
          name: name.value.trim(),
          triton_model_name: offer.value,
          triton_model_version: version.value.trim(),
          labels_file: labels.value.trim() || null,
          input_shape: shape.value.trim() || null,
          parser_type: parser.value.trim() || null,
        });
        put("models", saved);
        announce(`${saved.name} is added`);
      },
      done: () => page.go("#/models"),
    }),
  );
  check();
  ask();
}
