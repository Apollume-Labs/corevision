import { h, memo } from "../dom.js";
import { capital, clock, duration, percent } from "../format.js";
import { feedState, hadGap, openedAt, seen } from "../feed.js";
import { refresh, store, subscribe } from "../store.js";
import { button, empty, errorNote, loading } from "../widgets.js";

const SHOWN = 200; // rows, so that the page stays quick; each pipeline also keeps this many

export default function events(root, page) {
  let kind = null;
  const byCamera = h("select", { id: "by-camera", onChange: draw });
  const kinds = h("div", { class: "pills", role: "group", "aria-label": "Kind of object" });
  const tools = h("div", { hidden: true }, kinds, h("div", { class: "field tools" }, h("label", { for: "by-camera" }, "Camera"), byCamera));
  const note = h("p", { class: "lead" });
  const cut = h("p", { class: "lead", hidden: true });
  const body = h("div", {}, loading("Loading"));
  root.append(h("h1", { tabindex: "-1" }, "Events"), note, tools, cut, body);
  const rebuildKinds = memo(kinds);
  const rebuildCameras = memo(byCamera);
  const rebuild = memo(body);

  function draw() {
    if (!store.pipelines) {
      if (store.error) {
        tools.hidden = true;
        rebuild(["error", store.error.message], () => errorNote(store.error, { retry: refresh }));
      }
      return;
    }
    const all = seen(store.pipelines);
    const names = new Map(store.cameras.map((c) => [c.id, c.name]));
    const present = [...new Set(all.map((s) => s.camera))].map((id) => [String(id), names.get(id) ?? "Deleted camera"]);
    const camera = byCamera.value;
    rebuildCameras(present, () => [h("option", { value: "" }, "All cameras"), present.map(([v, label]) => h("option", { value: v }, label))]);
    byCamera.value = present.some(([v]) => v === camera) ? camera : "";

    const here = all.filter((s) => !byCamera.value || String(s.camera) === byCamera.value);
    const counts = new Map();
    for (const s of here) counts.set(s.class, (counts.get(s.class) ?? 0) + 1);
    if (kind && !counts.has(kind)) counts.set(kind, 0);
    const choices = [[null, "Everything", here.length], ...[...counts].sort(([a], [b]) => a.localeCompare(b)).map(([name, n]) => [name, capital(name), n])];
    rebuildKinds([choices, kind], () =>
      choices.map(([name, label, n]) =>
        button([label, " ", h("span", { class: "count" }, n)], () => ((kind = name), draw()), {
          kind: "pill",
          "aria-pressed": String(kind === name),
          "data-key": `k:${name ?? ""}`,
        }),
      ),
    );
    tools.hidden = all.length === 0;
    note.textContent = words();

    const chosen = here.filter((s) => kind === null || s.class === kind);
    cut.textContent = chosen.length > SHOWN ? `The newest ${SHOWN} of ${chosen.length} are shown. Choose a kind or a camera to see others.` : "";
    cut.hidden = chosen.length <= SHOWN;
    const rows = chosen
      .slice(0, SHOWN)
      .map((s) => ({
        time: clock(s.first * 1000),
        name: capital(s.class) + (s.count > 1 ? `, up to ${s.count}` : ""),
        camera: names.get(s.camera) ?? "Deleted camera",
        score: percent(s.score),
        seen: s.inView ? "In view" : duration(s.last - s.first),
        inView: s.inView,
      }));
    const running = store.pipelines.some((p) => p.state === "RUNNING");
    rebuild([rows, running], () => {
      if (rows.length === 0) {
        return running
          ? empty("Nothing seen so far", "Objects appear here as soon as a camera sees them.")
          : empty("Nothing is running", "Objects appear here while a pipeline runs.", h("a", { href: "#/pipelines" }, "Go to the pipelines"));
      }
      return h(
        "table",
        { class: "events" },
        h("caption", { class: "visually-hidden" }, "Seen objects, newest first"),
        h("thead", {}, h("tr", {}, ["Time", "Object", "Camera", "Sure", "Seen for"].map((t) => h("th", { scope: "col" }, t)))),
        h(
          "tbody",
          {},
          rows.map((r) =>
            h("tr", {}, h("td", {}, r.time), h("td", { class: "strong" }, r.name), h("td", {}, r.camera), h("td", {}, r.score), h("td", { class: r.inView ? "now" : "" }, r.seen)),
          ),
        ),
      );
    });
  }

  function words() {
    const running = store.pipelines.filter((p) => p.state === "RUNNING");
    const lost = running.filter((p) => ["waiting", "refused"].includes(feedState(p.id).state));
    const since = `Everything seen since you opened this page at ${clock(openedAt)}, up to the newest ${SHOWN} of each pipeline. Older events are not kept.`;
    if (lost.length > 0) return `The connection to ${lost.map((p) => p.name).join(", ")} is lost, so new events are missing. Trying again.`;
    return running.some((p) => hadGap(p.id)) ? `${since} The connection was away for a while, so some may be missing.` : since;
  }

  page.onLeave(subscribe(draw));
  const ticker = setInterval(() => !document.hidden && draw(), 1000);
  page.onLeave(() => clearInterval(ticker));
}
