import { api } from "./api.js";
import { setMeasured } from "./feed.js";
import { store } from "./store.js";

// Asks what every running pipeline measures. One that does not answer is left out.
export async function readMeasured(signal) {
  const running = (store.pipelines ?? []).filter((p) => p.state === "RUNNING");
  await Promise.all(running.map((p) => api.metrics(p.id, signal).then((metrics) => setMeasured(p.id, metrics), () => {})));
}
