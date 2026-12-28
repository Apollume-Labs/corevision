import { api } from "../api.js";
import { h, memo, replace } from "../dom.js";
import { CHOOSE_CAMERA, describe } from "../errors.js";
import { cameraNow, inBackground, isSilent, keyOf } from "../feed.js";
import { capital } from "../format.js";
import { icon, mark } from "../icons.js";
import { copyOf, createPictures, lastPicture, pictureOfKind } from "../pictures.js";
import { ACTIVE, looksFor, modelStatus } from "../status.js";
import { camerasOf, pipelineById, put, readModels, refresh, store, subscribe } from "../store.js";
import { announce, checkbox, empty, errorNote, field, form, loading, numberOrNull, statusLabel } from "../widgets.js";

const EVERY = [
  [0, "Every picture"],
  [1, "Every 2nd picture"],
  [2, "Every 3rd picture"],
  [4, "Every 5th picture"],
];

// A new scenario, or the change of the one in the address: its cameras, its model, and what it reports.
export default function scenarioForm(root, page) {
  const id = page.params[0] ?? null;
  const head = () => h("div", { class: "bar" }, h("h1", { tabindex: "-1" }, id === null ? "New scenario" : "Change a scenario"));
  const body = h("div", { class: "fill" }, head(), h("div", { class: "simple" }, loading("Loading")));
  const rebuild = memo(body);
  root.append(body);
  let open = false; // then what was typed must not be lost to a redraw
  const inUse = createPictures(root, () => {});
  page.onLeave(() => inUse.stop());

  function draw() {
    if (open || page.signal.aborted) return;
    if (!store.pipelines || !store.models) {
      if (store.error) rebuild(["error", store.error.message], () => [head(), h("div", { class: "simple" }, errorNote(store.error, { retry: refresh }))]);
      return;
    }
    const pipeline = id === null ? null : pipelineById(id);
    if (id !== null && !pipeline) {
      rebuild("gone", () => [head(), h("div", { class: "simple" }, empty("This scenario does not exist.", "It may have been deleted."))]);
      return;
    }
    if (pipeline && ACTIVE.has(pipeline.state)) {
      rebuild(["active", pipeline.name], () => [head(), h("div", { class: "simple" }, empty(`${pipeline.name} is running`, "Stop it first, then change it.", h("a", { class: "button", href: `#/live/${id}` }, "Go to its picture")))]);
      return;
    }
    open = true;
    replace(body, build(pipeline));
    if (pipeline) page.title(`Change ${pipeline.name}`);
    body.querySelector("input")?.focus();
  }

  function build(pipeline) {
    let made = pipeline; // after a start that failed, the next try must not create it again
    const order = [...(pipeline?.camera_ids ?? [])];
    let modelId = pipeline?.model_id ?? (store.models.length === 1 ? store.models[0].id : null);
    const number = (value, props) => h("input", { type: "number", required: true, value: String(value), ...props });
    const name = h("input", { type: "text", required: true, maxlength: 100, autocomplete: "off", placeholder: "For example: Goods entrance", value: pipeline?.name ?? "" });

    // ---- 1. Cameras

    const places = new Map();
    const count = () => places.forEach((place, camera) => replace(place, order.includes(camera) && String(order.indexOf(camera) + 1)));
    const cameraChoices = store.cameras.map((camera) => {
      const place = h("span", { class: "place" });
      places.set(camera.id, place);
      const box = h("input", {
        type: "checkbox",
        checked: order.includes(camera.id),
        onChange: () => {
          if (box.checked) order.push(camera.id);
          else order.splice(order.indexOf(camera.id), 1);
          count();
          sum();
        },
      });
      const { status, watched } = cameraNow(camera);
      const state = !camera.enabled ? "Switched off" : status === "offline" ? (watched ? "No signal" : "No signal when last checked") : null;
      const kept = lastPicture(camera.id);
      return h("label", { class: "choice" }, box, h("span", { class: "choice-picture" }, kept ? copyOf(kept) : icon("camera", 26, 1.4)), h("span", { class: "choice-words" }, h("b", {}, camera.name), state && h("span", { class: "warning" }, state)), place);
    });
    count();

    // ---- 2. Model

    const modelChoices = store.models.map((model) => {
      const radio = h("input", {
        type: "radio",
        name: "model",
        checked: model.id === modelId,
        onChange: () => {
          modelId = model.id;
          sum();
        },
      });
      const status = modelStatus(model.status);
      const picture = (model.classes ?? []).map(pictureOfKind).find(Boolean);
      return h(
        "label",
        { class: "choice" },
        radio,
        h("span", { class: "choice-picture square" }, picture ? copyOf(picture) : icon("model", 26, 1.4)),
        h("span", { class: "choice-words" }, h("b", {}, model.name), h("span", { class: "quiet" }, capital(looksFor(model).text)), model.status !== "available" && statusLabel(status)),
      );
    });

    // ---- 3. What it reports

    const before = pipeline?.threshold ?? 0.5;
    let sure = before; // stays exact until the slider is moved
    const shown = h("b", {}, `${Math.round(before * 100)}%`);
    const threshold = h("input", {
      type: "range",
      min: 0,
      max: 100,
      step: 1,
      value: String(Math.round(before * 100)),
      onInput: () => {
        sure = Number(threshold.value) / 100;
        replace(shown, `${threshold.value}%`);
      },
    });
    const tracker = checkbox("tracker_enabled", "Follow objects", pipeline?.tracker_enabled ?? true, "Gives each object a number that stays the same while it is in view.");
    const skips = pipeline?.infer_interval ?? 0;
    const choices = EVERY.some(([value]) => value === skips) ? EVERY : [...EVERY, [skips, `One of ${skips + 1} pictures`]];
    const interval = h("select", {}, choices.map(([value, label]) => h("option", { value, selected: value === skips }, label)));
    const batch = number(pipeline?.batch_size ?? "", { min: 1, max: 64, step: 1, required: false });
    const port = number(pipeline?.output_rtsp_port ?? "", { min: 1024, max: 65535, step: 1, required: Boolean(pipeline) });
    const width = number(pipeline?.width ?? 1280, { min: 128, max: 7680, step: 2 });
    const height = number(pipeline?.height ?? 720, { min: 128, max: 4320, step: 2 });

    const summary = h("p", { class: "quiet" });
    function sum() {
      const model = store.models.find((m) => m.id === modelId);
      const names = order.map((c) => store.cameras.find((camera) => camera.id === c)?.name).filter(Boolean);
      replace(summary, names.length === 0 ? "Choose a camera." : !model ? "Choose a model." : `${names.join(", ")}: looks for ${looksFor(model).text}.`);
    }
    sum();

    function values() {
      const all = {
        name: name.value.trim(),
        camera_ids: [...order],
        model_id: modelId,
        threshold: sure,
        tracker_enabled: tracker.control.checked,
        infer_interval: Number(interval.value),
        batch_size: numberOrNull(batch),
        output_rtsp_port: numberOrNull(port),
        width: Number(width.value),
        height: Number(height.value),
      };
      if (!made) return all;
      // An empty port of a new one was filled in by the API.
      if (all.output_rtsp_port === null) delete all.output_rtsp_port;
      // Send the cameras also when they look the same: that is how a deleted one is given up.
      return Object.fromEntries(
        Object.entries(all).filter(([key, value]) => (key === "camera_ids" && made.missing.length > 0) || JSON.stringify(value) !== JSON.stringify(made[key])),
      );
    }

    const part = (n, title, text, ...content) => h("section", { class: "step" }, h("div", { class: "step-head" }, mark("ok", 18), h("h2", {}, `${n}. ${title}`), h("p", { class: "quiet" }, text)), content);
    const group = (name_, legend, content) => h("fieldset", { class: "field choices", "data-field": name_ }, h("legend", { class: "visually-hidden" }, legend), content, h("p", { class: "field-error" }));
    const needed = (text, label, href) => h("div", { class: "note" }, h("p", {}, text), h("a", { class: "button", href }, label));

    return form({
      content: null,
      submitLabel: pipeline ? "Save" : "Start",
      busyLabel: pipeline ? "Saving" : "Starting",
      check: () => ({ ...(order.length === 0 && { camera_ids: CHOOSE_CAMERA }), ...(modelId === null && { model_id: "Choose a model." }) }),
      layout: ({ send, problem }) => [
        h("div", { class: "bar" }, h("div", { class: "bar-title" }, h("h1", { tabindex: "-1" }, pipeline ? `Change ${pipeline.name}` : "New scenario"), summary), h("div", { class: "actions" }, h("a", { class: "button", href: pipeline ? `#/live/${id}` : "#/" }, "Cancel"), send)),
        h("div", { class: "simple above" }, pipeline?.missing.length > 0 && h("div", { class: "note bad" }, h("p", {}, `Deleted: ${pipeline.missing.join(", ")}. Choose what to use instead.`)), problem, h("div", { class: "name-field" }, field("name", "Name", name))),
        h(
          "div",
          { class: "steps" },
          part(1, "Cameras", "The picture shows them in the order you choose them.", cameraChoices.length > 0 ? group("camera_ids", "Cameras", cameraChoices) : needed("There are no cameras yet.", "Add a camera", "#/cameras")),
          part(2, "Model", "It decides what is seen.", modelChoices.length > 0 ? group("model_id", "Model", modelChoices) : needed("There are no models yet.", "Add a model", "#/models/add")),
          part(
            3,
            "Results",
            "What you and your programs get.",
            field("threshold", ["Report from ", shown, " sure"], threshold, "Anything less sure is left out. At the picture you can only go higher."),
            field("infer_interval", "Look at", interval, "Fewer pictures need less of the graphics card."),
            tracker.element,
            h(
              "details",
              { class: "more-settings" },
              h("summary", {}, "More settings"),
              h("p", { class: "hint" }, "You can leave these as they are."),
              field("output_rtsp_port", "Preview port", port, pipeline ? null : "Empty takes the next free one."),
              field("batch_size", "Batch size", batch, "Pictures checked together. Empty means one of each camera, or as many as the model takes."),
              h("div", { class: "pair" }, field("width", "Picture width", width), field("height", "Picture height", height)),
            ),
          ),
        ),
      ],
      async submit() {
        const data = values();
        if (!made) made = await api.createPipeline(data);
        else if (Object.keys(data).length > 0) made = await api.updatePipeline(made.id, data);
        put("pipelines", made);
        if (pipeline) {
          announce(`${made.name} is saved`);
          return;
        }
        try {
          made = await api.startPipeline(made.id);
        } catch (error) {
          // It is saved. Its page shows why it did not start, or offers Start again.
          announce(`${made.name} is saved, but it did not start. ${describe(error).message}`);
          refresh();
          return;
        }
        put("pipelines", made);
        announce(`${made.name} is starting`);
      },
      done: () => page.go(`#/live/${made.id}`),
    });
  }

  page.onLeave(subscribe(draw));
  readModels({ force: true }).then(draw, (error) => !store.models && !page.signal.aborted && rebuild(["error", error.message], () => h("div", { class: "simple" }, errorNote(error, { retry: () => page.go(location.hash) }))));

  // Pictures of cameras that other scenarios use, for the choice.
  const keeper = setInterval(() => {
    const running = inBackground() ? [] : (store.pipelines ?? []).filter((p) => p.state === "RUNNING");
    const without = running.filter((p) => camerasOf(p).some((c) => !lastPicture(c.id)));
    inUse.follow(without);
    inUse.keep(without, (p, c) => cameraNow(c).status === "online" && !isSilent(p.id, c.id), (p, c, track) => keyOf(p.id, c, track));
    if (!open) draw();
  }, 1000);
  page.onLeave(() => clearInterval(keeper));
}
