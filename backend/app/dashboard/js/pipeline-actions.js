import { api } from "./api.js";
import { pipelineActions } from "./status.js";
import { announce, button, confirmDialog } from "./widgets.js";

const VERBS = {
  start: ["Starting", (id) => api.startPipeline(id), "is starting"],
  stop: ["Stopping", (id) => api.stopPipeline(id), "has stopped"],
  restart: ["Restarting", (id) => api.restartPipeline(id), "is starting again"],
};

// The buttons of a pipeline and what they do, for the list and for its own page.
// `changed(pipeline)` gets the new state, `prominent` makes Start the main button of the page,
// `redraw` is called when `busy` or `errors` change.
export function pipelineControls({ changed, removed, redraw, edit, prominent = false }) {
  const busy = new Map(); // pipeline id -> what is being done
  const errors = new Map(); // pipeline id -> what went wrong last

  async function run(pipeline, verb) {
    const [doing, action, done] = VERBS[verb];
    errors.delete(pipeline.id);
    busy.set(pipeline.id, doing);
    redraw();
    try {
      changed(await action(pipeline.id));
      announce(`${pipeline.name} ${done}`);
    } catch (error) {
      errors.set(pipeline.id, error);
      announce(error.message);
    }
    busy.delete(pipeline.id);
    redraw(true);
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

  function buttons(pipeline) {
    const can = pipelineActions(pipeline);
    const blocked = busy.has(pipeline.id);
    const make = (name, label, allowed, onClick, kind = "") =>
      button(label, onClick, {
        kind,
        disabled: blocked || !allowed,
        "data-key": `p:${pipeline.id}:${name}`,
        "aria-label": `${label} ${pipeline.name}`,
      });
    const active = !can.edit;
    return [
      active
        ? make("run", "Stop", can.stop, () => run(pipeline, "stop"))
        : make("run", pipeline.state === "ERROR" ? "Try again" : "Start", can.start, () => run(pipeline, "start"), prominent ? "primary" : ""),
      make("restart", "Restart", can.restart, () => run(pipeline, "restart")),
      make("edit", "Edit", can.edit, () => edit(pipeline)),
      make("delete", "Delete", can.remove, () => remove(pipeline), "quiet-danger"),
    ];
  }

  return { busy, errors, buttons };
}
