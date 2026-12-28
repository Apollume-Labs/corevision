import { api } from "./api.js";
import { h } from "./dom.js";
import { describe, explain } from "./errors.js";
import { pipelineActions, pipelineStatus } from "./status.js";
import { dropOver, isCurrent, refresh, store } from "./store.js";
import { announce, button, confirmDialog, errorNote, original } from "./widgets.js";

const VERBS = {
  start: ["Starting", (id) => api.startPipeline(id), "is starting"],
  stop: ["Stopping", (id) => api.stopPipeline(id), "has stopped"],
  restart: ["Restarting", (id) => api.restartPipeline(id), "is starting again"],
};

const REST = 1000;

// The buttons of a pipeline and what they do, for every page that shows one.
// `changed(pipeline)` gets the new state, `redraw` is called when `busy` or `errors` change.
export function pipelineControls({ changed, removed, redraw, edit }) {
  const busy = new Map(); // pipeline id -> what is being done
  const errors = new Map(); // pipeline id -> what went wrong last
  // Start and Stop take turns in the same place, so the second click of a double click would undo the
  // first. After an answer the button rests.
  const resting = new Set();

  function rest(id) {
    resting.add(id);
    setTimeout(() => {
      resting.delete(id);
      redraw();
    }, REST);
  }

  async function run(pipeline, verb) {
    const [doing, action, done] = VERBS[verb];
    errors.delete(pipeline.id);
    busy.set(pipeline.id, doing);
    redraw();
    try {
      const next = await action(pipeline.id);
      busy.delete(pipeline.id);
      rest(pipeline.id);
      changed(next);
      announce(`${pipeline.name} ${done}`);
    } catch (error) {
      busy.delete(pipeline.id);
      rest(pipeline.id);
      errors.set(pipeline.id, error);
      announce(describe(error).message);
      refresh(); // the pipeline may have failed now
    }
    redraw();
  }

  function remove(pipeline) {
    confirmDialog({
      title: `Delete ${pipeline.name}?`,
      text: "Its settings are removed. Cameras and model stay.",
      label: "Delete scenario",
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
    const awake = !resting.has(pipeline.id);
    return can.edit
      ? make(pipeline, "run", pipeline.state === "ERROR" ? "Try again" : "Start", can.start && awake, () => run(pipeline, "start"), kind)
      : make(pipeline, "run", "Stop", can.stop && awake, () => run(pipeline, "stop"));
  }

  function others(pipeline) {
    const can = pipelineActions(pipeline);
    return [
      make(pipeline, "restart", "Restart", can.restart, () => run(pipeline, "restart")),
      make(pipeline, "edit", "Change", can.edit, () => edit(pipeline)),
      make(pipeline, "delete", "Delete", can.remove, () => remove(pipeline)),
    ];
  }

  function status(pipeline) {
    const doing = busy.get(pipeline.id);
    return doing ? { tone: "busy", label: doing } : pipelineStatus(pipeline.state, isCurrent());
  }

  const failure = (pipeline) =>
    pipeline.state === "ERROR" ? explain(pipeline.last_error ?? "It stopped, and no reason was given.", store.cameras ?? []) : null;

  // Everything that keeps the pipeline from running, or nothing.
  function reasons(pipeline, props = {}) {
    const failed = failure(pipeline);
    return [
      failed && [h("p", props, failed.message), original(failed.details, `p:${pipeline.id}:why`)],
      pipeline.missing.length > 0 && h("p", props, `Deleted: ${pipeline.missing.join(", ")}. Change the scenario to choose others.`),
    ].filter(Boolean);
  }

  // After a failed start the reason is in last_error already.
  function newError(pipeline) {
    const error = errors.get(pipeline.id);
    return error && describe(error).message !== failure(pipeline)?.message ? errorNote(error, { key: `p:${pipeline.id}:error` }) : null;
  }

  return {
    // For memo: changes whenever something here has to be drawn again.
    signature() {
      dropOver(errors);
      return [[...busy], [...resting], [...errors].map(([id, error]) => [id, error.message])];
    },
    main,
    others,
    status,
    reason: (pipeline) => [reasons(pipeline, { class: "reason" }), newError(pipeline)],
    note: (pipeline) => [reasons(pipeline).length > 0 && h("div", { class: "note bad" }, reasons(pipeline)), newError(pipeline)],
  };
}
