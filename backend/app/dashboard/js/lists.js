import { tell as tellAll } from "./tell.js";

// The cameras, pipelines and models of the API, shared by all pages.
//
// A slow answer must not undo a change: one that was asked for before the last change is dropped, and
// the list is asked for again at once.
export function createLists(api, { now = Date.now } = {}) {
  const lists = { pipelines: null, cameras: null, models: null, error: null, readAt: null, reachable: null };
  const listeners = new Set();
  const tell = () => tellAll(listeners);
  let edits = 0;
  let modelsAt = -Infinity;

  async function current(ask) {
    for (;;) {
      const before = edits;
      const answer = await ask();
      if (before === edits) return answer;
    }
  }

  async function read() {
    try {
      const [pipelines, cameras] = await current(() => Promise.all([api.pipelines(), api.cameras()]));
      Object.assign(lists, { pipelines, cameras, error: null, readAt: now() });
      const isKnown = (id) => id === null || lists.models?.some((m) => m.id === id);
      // The names of a model are null until the video runtime has answered once.
      if (!pipelines.every((p) => isKnown(p.model_id)) || lists.models?.some((m) => m.classes === null)) readModels();
    } catch (error) {
      // Keep the last lists, and what is made from them on the page: a notice says that they are old.
      if (error.code === "network" && lists.pipelines) return;
      lists.error = error;
    }
    tell();
  }

  // Rarely, because Triton can be slow to answer.
  async function readModels({ force = false } = {}) {
    if (!force && now() - modelsAt < 30000) return;
    modelsAt = now();
    try {
      lists.models = await current(() => api.models());
      tell();
    } catch (error) {
      if (force) throw error;
    }
  }

  return {
    lists,
    read,
    readModels,
    subscribe(listener) {
      listeners.add(listener);
      listener();
      return () => listeners.delete(listener);
    },
    setReachable(ok) {
      lists.reachable = ok;
      tell();
    },
    // Show the answer to a change at once. `list` is "pipelines", "cameras" or "models".
    put(list, item) {
      edits += 1;
      if (!lists[list]) return;
      const known = lists[list].some((x) => x.id === item.id);
      lists[list] = known ? lists[list].map((x) => (x.id === item.id ? item : x)) : [...lists[list], item];
      tell();
    },
    drop(list, id) {
      edits += 1;
      lists[list] = lists[list]?.filter((x) => x.id !== id) ?? null;
      tell();
    },
  };
}
