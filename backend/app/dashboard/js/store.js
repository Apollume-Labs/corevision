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

export const pipelineById = (id) => store.pipelines?.find((p) => p.id === id) ?? null;

// The cameras of a pipeline, in the order of its picture.
export const camerasOf = (pipeline) =>
  pipeline.camera_ids.map((id) => store.cameras?.find((c) => c.id === id)).filter(Boolean);
