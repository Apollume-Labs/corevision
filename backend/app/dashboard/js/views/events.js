import { h, memo, setText } from "../dom.js";
import { capital, clock, duration, percent } from "../format.js";
import { cameraNow, feedState, hadGap, inBackground, isSilent, keyOf, openedAt, seen } from "../feed.js";
import { drawBars } from "../graphs.js";
import { mark } from "../icons.js";
import { copyOf, createPictures, cutOf } from "../pictures.js";
import { refresh, store, subscribe } from "../store.js";
import { bar, button, copyButton, empty, errorNote, loading } from "../widgets.js";

const SHOWN = 200; // rows, so that the page stays quick; each pipeline also keeps this many

export default function events(root, page) {
  let kind = null;
  const byCamera = h("select", { id: "by-camera", onChange: draw });
  const kinds = h("div", { class: "pills", role: "group", "aria-label": "Kind of object" });
  const tools = h("div", { class: "event-tools", hidden: true }, kinds, h("div", { class: "tools" }, h("label", { for: "by-camera" }, "Camera"), byCamera));
  const note = h("p", { class: "quiet" });
  const cut = h("p", { class: "quiet", hidden: true });
  const body = h("div", {}, loading("Loading"));
  const laneNames = h("div", { class: "lane-names" });
  const timePicture = h("canvas", { class: "lanes bars", role: "img", "aria-label": "When objects of each kind were in view. The table below has the same objects." });
  const timeFrom = h("span", {});
  const kindsOverTime = h("section", { class: "event-time", hidden: true }, h("div", { class: "lane-box" }, laneNames, h("div", {}, timePicture, h("div", { class: "time-ends faint" }, timeFrom, h("span", {}, "Now")))));
  const detail = h("aside", { class: "detail", "aria-label": "The chosen object", hidden: true });
  const split = h("div", { class: "split" }, h("div", { class: "split-main" }, tools, cut, body), detail);
  let chosenKey = null;
  root.append(bar(h("h1", { tabindex: "-1" }, "Events"), note), kindsOverTime, split);
  const pictures = createPictures(root, () => {}); // for the cut-out of each object
  const rebuildLanes = memo(laneNames);
  const rebuildDetail = memo(detail);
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
        key: s.key,
        cut: Boolean(cutOf(s.key)),
        scenario: store.pipelines.find((p) => p.id === s.pipeline)?.name ?? "",
        time: clock(s.first * 1000),
        name: capital(s.class) + (s.count > 1 ? `, up to ${s.count}` : ""),
        camera: names.get(s.camera) ?? "Deleted camera",
        score: percent(s.score),
        seen: s.inView ? "In view" : duration(s.last - s.first),
        inView: s.inView,
      }));
    const running = store.pipelines.some((p) => p.state === "RUNNING");
    const now = Date.now();
    kindsOverTime.hidden = here.length === 0;
    if (here.length > 0) drawTime(here, counts, now);
    drawDetail(all.find((s) => s.key === chosenKey) ?? null, names);
    rebuild([rows, running, chosenKey], () => {
      if (rows.length === 0) {
        return running
          ? empty("Nothing seen so far", "Objects appear here as soon as a camera sees them.")
          : empty("Nothing is running", "Objects appear here while a scenario runs.", h("a", { class: "button", href: "#/" }, "Go to the overview"));
      }
      return h(
        "table",
        { class: "events" },
        h("caption", { class: "visually-hidden" }, "Seen objects, newest first"),
        h("thead", {}, h("tr", {}, ["Object", "Scenario", "Camera", "Sure", "In view for", "First seen"].map((t) => h("th", { scope: "col" }, t)))),
        h("tbody", {}, rows.map(tableRow)),
      );
    });
  }

  const tableRow = (r) => {
    const cut = cutOf(r.key);
    return h(
      "tr",
      { class: r.key === chosenKey ? "chosen" : null, onClick: () => choose(r.key) },
      h("td", {}, h("button", { type: "button", class: "event-name", "aria-pressed": String(r.key === chosenKey), "data-key": `e:${r.key}` }, h("span", { class: "event-cut" }, cut ? copyOf(cut) : mark("idle", 18)), r.name)),
      h("td", {}, r.scenario),
      h("td", {}, r.camera),
      h("td", {}, r.score),
      h("td", { class: r.inView ? "now" : "" }, r.seen),
      h("td", { class: "code" }, r.time),
    );
  };

  function choose(key) {
    chosenKey = key === chosenKey ? null : key;
    draw();
  }

  // One line for each kind, one bar for each object from its first to its last moment.
  function drawTime(rows, counts, now) {
    const kindsShown = [...counts].filter(([, n]) => n > 0).sort(([a, x], [b, y]) => y - x || a.localeCompare(b)).slice(0, 6).map(([name]) => name);
    const from = Math.min(openedAt, now - 60000);
    rebuildLanes(kindsShown.map((name) => [name, counts.get(name)]), () => kindsShown.map((name) => h("div", {}, h("b", {}, String(counts.get(name))), h("span", {}, name))));
    timePicture.style.setProperty("--rows", String(kindsShown.length));
    drawBars(timePicture, kindsShown.map((name) => rows.filter((s) => s.class === name).map((s) => [(s.first * 1000 - from) / (now - from), ((s.inView ? now : s.last * 1000) - from) / (now - from), s.key === chosenKey])));
    setText(timeFrom, clock(from));
  }

  function drawDetail(seenObject, names) {
    split.classList.toggle("with-detail", seenObject !== null);
    detail.hidden = seenObject === null;
    if (!seenObject) return;
    const { key, class: name, camera, pipeline, track, score, count: many, first, last, inView } = seenObject;
    const cutOut = cutOf(key);
    const scenario = store.pipelines.find((p) => p.id === pipeline)?.name ?? "Deleted scenario";
    const time = (seconds) => new Date(seconds * 1000).toISOString();
    rebuildDetail([key, Boolean(cutOut), Math.round(score * 100), inView ? Math.floor(last - first) : last, inView, scenario, many], () => {
      const json = h("pre", { class: "code", hidden: true }, JSON.stringify({ scenario: pipeline, camera_id: camera, class: name, track_id: track ?? null, score: Number(score.toFixed(3)), first: time(first), last: time(last) }, null, 2));
      return [
        h("div", { class: "detail-cut" }, cutOut ? copyOf(cutOut) : mark("idle", 64)),
        h("p", { class: "faint" }, cutOut ? "The picture is cut from the live video in your browser. It is not saved." : "No picture: its video was not open here when it was seen."),
        h("div", { class: "object-name" }, h("h2", {}, capital(name)), h("span", {}, percent(score))),
        h(
          "dl",
          { class: "facts" },
          [
            ["Scenario", scenario],
            ["Camera", names.get(camera) ?? "Deleted camera"],
            ["Number", Number.isInteger(track) ? String(track) : "None"],
            many > 1 && ["Together", `Up to ${many}`],
            ["First seen", clock(first * 1000)],
            [inView ? "In view for" : "Was in view for", duration(last - first)],
          ].filter(Boolean).map(([term, value]) => h("div", {}, h("dt", {}, term), h("dd", {}, value))),
        ),
        h("div", { class: "actions" }, h("a", { class: "button", href: `#/live/${pipeline}/${camera}`, "data-key": "detail:live" }, "See the camera"), copyButton("Copy as JSON", json, "The event is copied")),
        json,
      ];
    });
  }

  function words() {
    const running = store.pipelines.filter((p) => p.state === "RUNNING");
    const lost = running.filter((p) => ["waiting", "refused"].includes(feedState(p.id).state));
    const since = `Everything seen since you opened this page at ${clock(openedAt)}, up to the newest ${SHOWN} of each scenario. Older events are not kept.`;
    if (lost.length > 0) return `The connection to ${lost.map((p) => p.name).join(", ")} is lost, so new events are missing. Trying again.`;
    return running.some((p) => hadGap(p.id)) ? `${since} The connection was away for a while, so some may be missing.` : since;
  }

  page.onLeave(subscribe(draw));
  const ticker = setInterval(() => !document.hidden && draw(), 1000);
  const keeper = setInterval(() => {
    const running = inBackground() ? [] : (store.pipelines ?? []).filter((p) => p.state === "RUNNING");
    pictures.follow(running);
    if (!document.hidden) pictures.keep(running, (p, c) => cameraNow(c).status === "online" && !isSilent(p.id, c.id), (p, c, track) => keyOf(p.id, c, track));
  }, 400);
  page.onLeave(() => {
    clearInterval(ticker);
    clearInterval(keeper);
    pictures.stop();
  });
}
