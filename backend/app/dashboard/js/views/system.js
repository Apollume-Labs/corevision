import { readMeasured } from "../read-measured.js";
import { h, memo, setText } from "../dom.js";
import { measured } from "../feed.js";
import { duration, number } from "../format.js";
import { mark } from "../icons.js";
import { scenarioState } from "../scenario.js";
import { sortPipelines } from "../status.js";
import { camerasOf, isCurrent, store, subscribe } from "../store.js";
import { copyButton, statusLabel } from "../widgets.js";

const WHAT = {
  CoreVision: "Pages, API and logins",
  Database: "Cameras, models and scenarios",
  "Detection (Triton)": "Runs your models on the graphics card",
  Video: "Reads the cameras and sends the picture",
};

export default function system(root, page) {
  const title = h("h1", { tabindex: "-1" }, "System");
  const line = h("p", { class: "quiet" }, "Whether each part of CoreVision works.");
  const parts = h("div", {});
  const scenarios = h("div", {});
  const report = h("pre", { class: "code report" });
  const drawParts = memo(parts);
  const drawScenarios = memo(scenarios);
  const product = h("span", {});
  root.append(
    h("div", { class: "bar" }, h("div", { class: "bar-title" }, title, line), h("div", { class: "actions" }, copyButton("Copy a report", report, "The report is copied"))),
    parts,
    scenarios,
    h(
      "div",
      { class: "simple" },
      h("details", {}, h("summary", {}, "What the report says"), report),
      h("p", { class: "about" }, product, " by Apollume, created by Zakariae Mrabet. ", h("a", { href: "openapi.json" }, "API description (OpenAPI)")),
    ),
  );

  function draw() {
    const { version } = page.health;
    setText(product, version ? `CoreVision ${version}` : "CoreVision");
    const items = page.health.items();
    const wrong = items.filter((item) => item.tone === "bad");
    setText(title, wrong.length > 0 ? `${wrong.length} ${wrong.length === 1 ? "part does" : "parts do"} not work` : items.every((item) => item.tone === "ok") ? "Everything works" : "System");
    drawParts(items, () =>
      h("ul", { class: "parts" }, items.map((item) => h("li", { class: item.tone }, mark(item.tone, 44), h("h2", {}, item.name), WHAT[item.name] && h("p", { class: "quiet" }, WHAT[item.name]), h("p", { class: `state ${item.tone}` }, item.label), item.note && h("p", { class: "quiet" }, item.note)))),
    );
    const rows = sortPipelines(store.pipelines ?? []).map((p) => ({ id: p.id, name: p.name, state: scenarioState(p), model: store.models?.find((m) => m.id === p.model_id)?.name ?? "–", cameras: camerasOf(p).length, now: isCurrent() && p.state === "RUNNING" ? measured(p.id) : null }));
    drawScenarios(rows, () =>
      rows.length === 0
        ? null
        : h(
            "table",
            { class: "system-table" },
            h("caption", { class: "visually-hidden" }, "Scenarios"),
            h("thead", {}, h("tr", {}, ["Scenario", "State", "Model", "Cameras with a picture", "Pictures skipped", "Running for"].map((t) => h("th", { scope: "col" }, t)))),
            h("tbody", {}, rows.map((r) => h("tr", {}, h("td", {}, h("a", { href: `#/pipelines/${r.id}`, "data-key": `s:${r.id}` }, r.name)), h("td", {}, statusLabel(r.state)), h("td", {}, r.model), h("td", {}, r.now ? `${r.cameras - r.state.out.length} of ${r.cameras}` : "–"), h("td", {}, number(r.now?.frames_dropped ?? NaN)), h("td", {}, duration(r.now?.pipeline_uptime_seconds ?? NaN))))),
          ),
    );
    // No addresses and no names of cameras, so that it can be sent to somebody.
    setText(
      report,
      [`CoreVision ${version ?? "(version unknown)"}`, new Date().toISOString().slice(0, 16), navigator.userAgent, "", ...items.map((i) => `${i.name}: ${i.label}`), "", ...(store.pipelines ?? []).map((p) => `Scenario ${p.id}: ${p.state}${p.last_error ? `, ${p.last_error}` : ""}`)].join("\n"),
    );
  }
  page.onLeave(subscribe(draw));
  page.onLeave(page.health.subscribe(draw));
  page.poll(() => readMeasured(page.signal).then(draw), 4000);
}
