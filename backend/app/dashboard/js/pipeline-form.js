import { api } from "./api.js";
import { h, replace } from "./dom.js";
import { CHOOSE_CAMERA } from "./errors.js";
import { cameraNow } from "./feed.js";
import { modelStatus } from "./status.js";
import { announce, checkbox, errorNote, field, formDialog, numberOrNull } from "./widgets.js";

const AS_IS = "You can leave this as it is.";

// Create a pipeline, or edit `pipeline`. `saved` gets the answer of the API.
function offline(camera) {
  const { status, watched } = cameraNow(camera);
  return status === "offline" && (watched ? " (no signal)" : " (no signal when last checked)");
}

export function pipelineForm({ pipeline = null, saved, signal }) {
  const cameraBox = h("div", { class: "choices" }, h("p", { class: "hint" }, "Loading cameras"));
  const order = [...(pipeline?.camera_ids ?? [])];
  const model = h("select", { required: true, disabled: true }, h("option", { value: "" }, "Asking Triton"));
  const modelNote = h("div", {});
  const input = (value, props) => h("input", { type: "number", required: true, value: String(value), ...props });
  const name = h("input", { type: "text", required: true, maxlength: 100, autocomplete: "off", value: pipeline?.name ?? "" });
  const threshold = input(Number(((pipeline?.threshold ?? 0.5) * 100).toFixed(4)), { min: 0, max: 100, step: "any", inputmode: "decimal" });
  const tracker = checkbox(
    "tracker_enabled",
    "Follow objects",
    pipeline?.tracker_enabled ?? true,
    "Gives each object a number that stays the same while it is in view.",
  );
  const interval = input(pipeline?.infer_interval ?? 0, { min: 0, max: 300, step: 1 });
  const batch = input(pipeline?.batch_size ?? "", { min: 1, max: 64, step: 1, required: false });
  const port = input(pipeline?.output_rtsp_port ?? "", { min: 1024, max: 65535, step: 1, required: Boolean(pipeline) });
  const width = input(pipeline?.width ?? 1280, { min: 128, max: 7680, step: 2 });
  const height = input(pipeline?.height ?? 720, { min: 128, max: 4320, step: 2 });

  loadCameras();
  loadModels();

  async function loadCameras() {
    replace(cameraBox, h("p", { class: "hint" }, "Loading cameras"));
    try {
      const cameras = await api.cameras(signal);
      if (cameras.length === 0) {
        replace(cameraBox, h("p", { class: "hint" }, "There are no cameras yet. ", h("a", { href: "#/cameras" }, "Add a camera")));
        return;
      }
      const places = new Map();
      const number = () => {
        for (const [id, place] of places) {
          const at = order.indexOf(id);
          place.textContent = at < 0 ? "" : `Place ${at + 1}`;
        }
      };
      replace(
        cameraBox,
        cameras.map((camera) => {
          const place = h("span", { class: "place" });
          places.set(camera.id, place);
          const box = h("input", {
            type: "checkbox",
            checked: order.includes(camera.id),
            onChange: () => {
              if (box.checked) order.push(camera.id);
              else order.splice(order.indexOf(camera.id), 1);
              number();
            },
          });
          return h("label", {}, box, h("span", {}, camera.name, !camera.enabled && " (switched off)", camera.enabled && offline(camera)), place);
        }),
      );
      number();
    } catch (error) {
      if (!signal.aborted) replace(cameraBox, errorNote(error, { retry: loadCameras }));
    }
  }

  async function loadModels() {
    replace(modelNote);
    try {
      const models = await api.models(signal);
      replace(
        model,
        h("option", { value: "" }, models.length > 0 ? "Choose a model" : "No models yet"),
        models.map((m) =>
          h("option", { value: m.id, selected: m.id === pipeline?.model_id }, m.status === "available" ? m.name : `${m.name} (${modelStatus(m.status).label.toLowerCase()})`),
        ),
      );
      if (!pipeline && models.length === 1) model.value = String(models[0].id);
      model.disabled = models.length === 0;
      if (models.length === 0) replace(modelNote, h("p", { class: "hint" }, h("a", { href: "#/models" }, "Add a detection model")));
    } catch (error) {
      if (!signal.aborted) replace(modelNote, errorNote(error, { retry: loadModels }));
    }
  }

  function values() {
    const all = {
      name: name.value.trim(),
      camera_ids: [...order],
      model_id: Number(model.value),
      threshold: Number((Number(threshold.value) / 100).toFixed(6)),
      tracker_enabled: tracker.control.checked,
      infer_interval: Number(interval.value),
      batch_size: numberOrNull(batch),
      output_rtsp_port: numberOrNull(port),
      width: Number(width.value),
      height: Number(height.value),
    };
    if (!pipeline) return all;
    // Send the cameras also when they look the same: that is how a deleted one is given up.
    return Object.fromEntries(
      Object.entries(all).filter(
        ([key, value]) => (key === "camera_ids" && pipeline.missing.length > 0) || JSON.stringify(value) !== JSON.stringify(pipeline[key]),
      ),
    );
  }

  formDialog({
    title: pipeline ? `Edit ${pipeline.name}` : "Create pipeline",
    intro: pipeline?.missing.length > 0 ? `Deleted: ${pipeline.missing.join(", ")}. Choose what to use instead.` : null,
    content: [
      field("name", "Name", name),
      h(
        "fieldset",
        { class: "field", "data-field": "camera_ids", "data-hint": "camera-order" },
        h("legend", {}, "Cameras"),
        h("p", { class: "hint", id: "camera-order" }, "The live page shows them in the order you choose them."),
        cameraBox,
        h("p", { class: "field-error" }),
      ),
      field("model_id", "Model", model),
      modelNote,
      field("threshold", "How sure, at least", threshold, "In percent. Anything less sure is ignored. On the live page you can only go higher."),
      tracker.element,
      h(
        "details",
        {},
        h("summary", {}, "More settings"),
        field("output_rtsp_port", "Preview port", port, pipeline ? AS_IS : `${AS_IS} Empty takes the next free one.`),
        field("infer_interval", "Pictures to skip", interval, `${AS_IS} 0 checks every picture, 1 skips every second one.`),
        field("batch_size", "Batch size", batch, `${AS_IS} Pictures checked together. Empty means one of each camera, or as many as the model takes.`),
        h("div", { class: "pair" }, field("width", "Picture width", width), field("height", "Picture height", height)),
      ),
    ],
    submitLabel: pipeline ? "Save" : "Create pipeline",
    busyLabel: pipeline ? "Saving" : "Creating",
    check: () => (order.length > 0 ? {} : { camera_ids: CHOOSE_CAMERA }),
    async submit() {
      const data = values();
      const result = pipeline
        ? Object.keys(data).length > 0
          ? await api.updatePipeline(pipeline.id, data)
          : pipeline
        : await api.createPipeline(data);
      announce(`${result.name} is saved`);
      saved(result);
    },
  });
}
