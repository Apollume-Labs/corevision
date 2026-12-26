import { api } from "../api.js";
import { h, memo } from "../dom.js";
import { count } from "../format.js";
import { ACTIVE, cameraStatus, pipelineStatus, sortPipelines } from "../status.js";
import { empty, errorNote, loading, statusLabel } from "../widgets.js";

export default function overview(root, page) {
  const running = h("div", {}, loading("Loading pipelines"));
  const cameras = h("div", {}, loading("Loading cameras"));
  const system = h("div", {});
  root.append(
    h("h1", { tabindex: "-1" }, "Overview"),
    h(
      "div",
      { class: "overview" },
      h("section", { "aria-labelledby": "running" }, h("h2", { id: "running" }, "Pipelines"), running),
      h(
        "div",
        {},
        h("section", { "aria-labelledby": "system" }, h("h2", { id: "system" }, "System"), system),
        h("section", { "aria-labelledby": "cams" }, h("h2", { id: "cams" }, "Cameras"), cameras),
      ),
    ),
  );

  const drawSystem = memo(system);
  page.onLeave(page.health.subscribe(() => drawSystem(page.health.items(), () => systemList(page.health.items()))));

  const drawPipelines = memo(running);
  const drawCameras = memo(cameras);
  const poll = page.poll(async () => {
    let lists;
    try {
      lists = await Promise.all([api.pipelines(page.signal), api.cameras(page.signal)]);
    } catch (error) {
      if (page.signal.aborted) return;
      // Keep the last known lists: the bar at the top says that they are old.
      if (error.code === "network" && running.querySelector(".rows, .empty")) return;
      drawPipelines(["error", error.message], () => errorNote(error, { retry: () => poll.now() }));
      drawCameras(["error"], () => h("p", { class: "quiet" }, "Not known now."));
      return;
    }
    const [pipelines, cams] = lists;
    drawPipelines([pipelines, cams.length], () => pipelineList(pipelines, cams.length));
    drawCameras(cams, () => cameraSummary(cams));
  }, 3000);
}

function systemList(items) {
  return h(
    "ul",
    { class: "plain system" },
    items.map((item) =>
      h(
        "li",
        {},
        h("span", { class: "system-name" }, item.name),
        statusLabel(item),
        item.note && h("p", { class: "quiet" }, item.note),
      ),
    ),
  );
}

function pipelineList(pipelines, cameraCount) {
  if (pipelines.length === 0) {
    return empty(
      "No pipelines yet",
      "A pipeline connects cameras to a model. Set it up in three steps.",
      h(
        "ol",
        { class: "steps" },
        h("li", {}, h("a", { href: "#/cameras" }, cameraCount > 0 ? `Cameras: ${cameraCount} added` : "Add a camera")),
        h("li", {}, h("a", { href: "#/models" }, "Register a model")),
        h("li", {}, h("a", { href: "#/pipelines" }, "Create a pipeline and start it")),
      ),
    );
  }
  const sorted = sortPipelines(pipelines);
  const shown = sorted.filter((p) => ACTIVE.has(p.state) || p.state === "ERROR");
  const others = pipelines.length - shown.length;
  return [
    shown.length === 0 &&
      empty("Nothing is running", "Start a pipeline to detect objects on its cameras."),
    shown.length > 0 && h(
      "ul",
      { class: "rows" },
      shown.map((p) =>
        h(
          "li",
          { class: "row" },
          h(
            "div",
            { class: "row-main" },
            h("a", { class: "row-title", href: `#/pipelines/${p.id}`, "data-key": `p:${p.id}` }, p.name),
            h("p", { class: "quiet" }, count(p.camera_ids.length, "camera")),
            p.state === "ERROR" && h("p", { class: "reason" }, p.last_error ?? "No reason was given."),
          ),
          statusLabel(pipelineStatus(p.state)),
        ),
      ),
    ),
    h(
      "p",
      { class: "more" },
      h("a", { href: "#/pipelines" }, others > 0 ? `All pipelines, ${others} not running` : "All pipelines"),
    ),
  ];
}

function cameraSummary(cameras) {
  if (cameras.length === 0) return h("p", { class: "quiet" }, "None yet. ", h("a", { href: "#/cameras" }, "Add a camera"));
  const offline = cameras.filter((c) => c.enabled && c.status === "offline");
  const online = cameras.filter((c) => c.enabled && c.status === "online").length;
  return [
    h("p", {}, `${online} of ${cameras.length} online`),
    offline.length > 0 &&
      h(
        "ul",
        { class: "plain" },
        offline.slice(0, 5).map((c) =>
          h("li", {}, h("span", {}, c.name), statusLabel(cameraStatus(c)), h("p", { class: "quiet" }, c.status_reason)),
        ),
      ),
    h("p", { class: "more" }, h("a", { href: "#/cameras" }, "All cameras")),
  ];
}
