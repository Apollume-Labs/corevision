import { createCommand } from "./command.js";
import { h, memo, replace } from "./dom.js";
import { mark } from "./icons.js";
import { switchLook } from "./look.js";
import { countInView, scenarioState } from "./scenario.js";
import { sortPipelines } from "./status.js";
import { store, subscribe } from "./store.js";

// What stays around every page: the scenarios in the menu, what is wrong at System, and Ctrl K.

const byName = (pipelines) => [...pipelines].sort((a, b) => a.name.localeCompare(b.name));

// `extensions()` gives the links that extensions bring.
export function startShell({ extensions }) {
  const box = document.getElementById("scenarios");
  const rebuild = box && memo(box);
  let here = "";

  function draw() {
    if (!box || !store.pipelines) return;
    const rows = byName(store.pipelines).map((p) => ({ id: p.id, name: p.name, state: scenarioState(p), count: countInView(p) }));
    const at = /^\/(?:live|pipelines)\/(\d+)/.exec(here)?.[1];
    rebuild([rows, at], () =>
      rows.length === 0
        ? h("p", { class: "side-empty" }, "None yet")
        : rows.map(({ id, name, state, count }) =>
            h(
              "a",
              { href: `#/live/${id}`, class: state.tone, title: `${name}: ${state.label}`, "aria-current": String(id) === at ? "page" : null, "data-key": `menu:${id}` },
              mark(state.tone, 16),
              h("span", { class: "side-name" }, name),
              h("span", { class: "visually-hidden" }, `, ${state.label}${count === null ? "" : ", in view: "}`),
              count !== null && h("span", { class: "side-count" }, String(count)),
            ),
          ),
    );
  }
  subscribe(draw);
  setInterval(() => !document.hidden && draw(), 1000);

  const go = (name, address, icon, words) => ({ name, icon, words, run: () => (location.hash = `#${address}`) });
  const command = createCommand(() => [
    {
      title: "Go to",
      items: [
        ...sortPipelines(store.pipelines ?? []).map((p) => {
          const { tone, label } = scenarioState(p);
          return { name: p.name, tone, hint: label, words: "scenario pipeline", run: () => (location.hash = `#/live/${p.id}`) };
        }),
        go("Overview", "/", "home", "start"),
        go("Events", "/events", "events", "seen objects"),
        go("Models", "/models", "model"),
        go("Cameras", "/cameras", "camera"),
        go("Connect", "/connect", "plug", "api code program websocket grafana prometheus python"),
        go("System", "/system", "pulse", "health works"),
        go("Account", "/account", "user", "password log out"),
        ...extensions().map(({ label, address }) => go(label, address, "right")),
      ],
    },
    {
      title: "Do",
      items: [
        go("New scenario", "/new", "plus", "create pipeline"),
        go("Add a camera", "/cameras", "camera", "rtsp"),
        go("Add a model", "/models/add", "model", "onnx"),
        go("Make a token for my program", "/account", "plug", "api"),
        { name: "Light or dark", icon: "sun", words: "look theme", run: switchLook },
      ],
    },
  ]);
  document.getElementById("search")?.addEventListener("click", command.open);

  return {
    // The address that is shown now.
    at(path) {
      here = path;
      command.close();
      draw();
      for (const link of document.querySelectorAll("nav a")) {
        const target = link.getAttribute("href").slice(1);
        if (target.startsWith("/live/")) continue; // drawn above
        if (target === path || (target !== "/" && path.startsWith(`${target}/`))) link.setAttribute("aria-current", "page");
        else link.removeAttribute("aria-current");
      }
    },
    health(items) {
      const trouble = document.getElementById("trouble");
      const bad = items.filter((item) => item.tone === "bad").length;
      const words = bad > 0 ? `${bad} not working` : items.every((item) => item.tone === "ok") ? "All working" : null;
      trouble.className = bad > 0 ? "trouble" : "";
      replace(trouble, words && [h("span", { class: "visually-hidden" }, ": "), words]);
    },
  };
}
