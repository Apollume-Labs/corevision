import { api, onReach } from "./api.js";
import { createLists } from "./lists.js";
import { poll } from "./poll.js";

const shared = createLists(api);
export const store = shared.lists;
export const { subscribe, readModels, put, drop } = shared;

const reading = poll(shared.read, 2000);
export const refresh = () => reading.now();

onReach((ok) => {
  shared.setReachable(ok);
  if (ok) refresh();
});

// Whether what the API said last can be shown as the state of now.
export const isCurrent = () => store.reachable !== false && store.error === null;

// Takes the errors away that said that the API or its database is away, when it is back. They stay long
// enough to be read, also after a short interruption.
const AWAY = new Set(["network", "database_unavailable"]);
export function dropOver(errors) {
  if (!isCurrent()) return;
  for (const [id, error] of errors) if (AWAY.has(error.code) && store.readAt - error.at > 3000) errors.delete(id);
}

export const pipelineById = (id) => store.pipelines?.find((p) => p.id === id) ?? null;

// The cameras of a pipeline, in the order of its picture.
export const camerasOf = (pipeline) =>
  pipeline.camera_ids.map((id) => store.cameras?.find((c) => c.id === id)).filter(Boolean);
