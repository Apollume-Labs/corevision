import { api } from "./api.js";
import { h } from "./dom.js";
import { pipelineActions, pipelineStatus } from "./status.js";
import { isCurrent } from "./store.js";
import { announce, button, confirmDialog, errorNote } from "./widgets.js";

const VERBS = {
  start: ["Starting", (id) => api.startPipeline(id), "is starting"],
  stop: ["Stopping", (id) => api.stopPipeline(id), "has stopped"],
  restart: ["Restarting", (id) => api.restartPipeline(id), "is starting again"],
};

// The buttons of a pipeline and what they do, for every page that shows one.
// `changed(pipeline)` gets the new state, `redraw` is called when `busy` or `errors` change.
export function pipelineControls({ changed, removed, redraw, edit }) {
  const busy = new Map(); // pipeline id -> what is being done
  const errors = new Map(); // pipeline id -> what went wrong last

  async function run(pipeline, verb) {
    const [doing, action, done] = VERBS[verb];
    errors.delete(pipeline.id);
    busy.set(pipeline.id, doing);
    redraw();
    try {
      const next = await action(pipeline.id);
      busy.delete(pipeline.id);
      changed(next);
      announce(`${pipeline.name} ${done}`);
    } catch (error) {
      busy.delete(pipeline.id);
      errors.set(pipeline.id, error);
      announce(error.message);
    }
    redraw();
  }

  function remove(pipeline) {
    confirmDialog({
      title: `Delete ${pipeline.name}?`,
      text: "Its settings are removed. Cameras and model stay.",
      label: "Delete pipeline",
      busyLabel: "Deleting",
      async action() {
        await api.deletePipeline(pipeline.id);
        announce(`${pipeline.name} is deleted`);
        removed(pipeline);
      },
    });
  }

  const make = (pipeline, name, label, allowed, onClick, kind = "") =>
    button(label, onClick, {
      kind,
      disabled: busy.has(pipeline.id) || !allowed,
      "data-key": `p:${pipeline.id}:${name}`,
      "aria-label": `${label} ${pipeline.name}`,
    });

  // The one button that fits the state: Start or Stop.
  function main(pipeline, kind = "") {
    const can = pipelineActions(pipeline);
    return can.edit
      ? make(pipeline, "run", pipeline.state === "ERROR" ? "Try again" : "Start", can.start, () => run(pipeline, "start"), kind)
      : make(pipeline, "run", "Stop", can.stop, () => run(pipeline, "stop"));
  }

  function rest(pipeline) {
    const can = pipelineActions(pipeline);
    return [
      make(pipeline, "restart", "Restart", can.restart, () => run(pipeline, "restart")),
      make(pipeline, "edit", "Edit", can.edit, () => edit(pipeline)),
      make(pipeline, "delete", "Delete", can.remove, () => remove(pipeline)),
    ];
  }

  function status(pipeline) {
    const doing = busy.get(pipeline.id);
    return doing ? { tone: "busy", label: doing } : pipelineStatus(pipeline.state, isCurrent());
  }

  // Everything that keeps the pipeline from running, or nothing.
  function reasons(pipeline) {
    return [
      pipeline.state === "ERROR" && (pipeline.last_error ?? "It stopped, and no reason was given."),
      pipeline.missing.length > 0 && `Deleted: ${pipeline.missing.join(", ")}. Edit the pipeline to choose others.`,
    ].filter(Boolean);
  }

  // After a failed start the reason is in last_error already.
  function newError(pipeline) {
    const error = errors.get(pipeline.id);
    return error && !(pipeline.state === "ERROR" && pipeline.last_error === error.message) ? errorNote(error) : null;
  }

  return {
    busy,
    errors,
    main,
    rest,
    status,
    reason: (pipeline) => [reasons(pipeline).map((text) => h("p", { class: "reason" }, text)), newError(pipeline)],
    note: (pipeline) => [
      reasons(pipeline).length > 0 && h("div", { class: "note bad" }, reasons(pipeline).map((text) => h("p", {}, text))),
      newError(pipeline),
    ],
  };
}
