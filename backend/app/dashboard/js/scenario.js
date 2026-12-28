import { cameraNow, hasEvents, inView, isSilent } from "./feed.js";
import { cameraHelp, pipelineStatus } from "./status.js";
import { camerasOf, isCurrent } from "./store.js";

// How a pipeline is doing, in one state for the menu and the overview: also a camera without a picture
// makes it need somebody. The pages call a pipeline a scenario.
export function scenarioState(pipeline) {
  const status = pipelineStatus(pipeline.state, isCurrent());
  if (!isCurrent() || pipeline.state !== "RUNNING") return { ...status, out: [], needsYou: status.tone === "bad" };
  const out = camerasOf(pipeline)
    .map(cameraNow)
    .filter((camera) => camera.status === "offline" || isSilent(pipeline.id, camera.id));
  if (out.length === 0) return { ...status, out, needsYou: false };
  const all = out.length === pipeline.camera_ids.length;
  const label = all && out.length === 1 ? "No picture" : `No picture from ${out.map((c) => c.name).join(", ")}`;
  return { tone: "bad", label, out, needsYou: true };
}

export const whatIsWrong = (camera) => cameraHelp(camera.status === "offline" ? camera.status_reason : "no video received");

// Objects in view, or null when nothing is known.
export function countInView(pipeline) {
  return isCurrent() && pipeline.state === "RUNNING" && hasEvents(pipeline.id) ? inView(pipeline).length : null;
}
