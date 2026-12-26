import { api, lastAnswerAt, onReach } from "./api.js";
import { h, replace } from "./dom.js";
import { clock } from "./format.js";
import { poll } from "./poll.js";
import { systemHealth } from "./status.js";
import { button } from "./widgets.js";
import cameras from "./views/cameras.js";
import models from "./views/models.js";
import overview from "./views/overview.js";
import pipeline from "./views/pipeline.js";
import pipelines from "./views/pipelines.js";

const main = document.getElementById("main");
const ROUTES = [
  [/^\/$/, overview, "Overview"],
  [/^\/cameras$/, cameras, "Cameras"],
  [/^\/models$/, models, "Models"],
  [/^\/pipelines$/, pipelines, "Pipelines"],
  [/^\/pipelines\/([1-9]\d{0,9})$/, pipeline, "Pipeline"],
];

// Health, asked slowly: with Triton gone the answer takes seconds.
const health = {
  ready: null,
  error: null,
  reachable: null,
  listeners: new Set(),
  items: () => systemHealth(health),
  subscribe(listener) {
    health.listeners.add(listener);
    listener();
    return () => health.listeners.delete(listener);
  },
};

function healthChanged() {
  const items = health.items();
  const bad = items.filter((item) => item.tone === "bad");
  const top = document.getElementById("top-health");
  top.className = `top-health ${bad.length > 0 ? "bad" : ""}`;
  top.textContent = bad.length > 0 ? `${bad.map((item) => item.name).join(", ")}: not answering` : "";
  for (const listener of health.listeners) listener();
}

const healthPoll = poll(
  async () => {
    try {
      health.ready = await api.ready();
      health.error = null;
    } catch (error) {
      health.ready = null;
      health.error = error;
    }
    healthChanged();
  },
  () => (health.reachable === false ? 3000 : 10000),
);

async function readVersion() {
  try {
    const { version } = await api.health();
    document.getElementById("version").textContent = version;
  } catch {
    // Read again when the API is back.
  }
}

onReach((ok) => {
  const back = ok && health.reachable === false;
  health.reachable = ok;
  const lost = document.getElementById("lost");
  if (ok) lost.replaceChildren();
  else {
    const at = lastAnswerAt();
    lost.textContent = at
      ? `Nightglass does not answer. States and lists are from ${clock(at)}. Connecting again by itself.`
      : "Nightglass does not answer. Connecting again by itself.";
  }
  healthChanged();
  if (back) {
    healthPoll.now();
    current?.refresh();
  }
  if (ok) readVersion();
});

let current = null;

function open() {
  current?.leave();
  document.querySelectorAll("dialog").forEach((dialog) => dialog.close());
  const path = location.hash.replace(/^#/, "") || "/";
  const route = ROUTES.map(([pattern, view, title]) => ({ match: pattern.exec(path), view, title })).find(
    (r) => r.match,
  );
  const life = new AbortController();
  const polls = [];
  const cleanups = [];
  const page = {
    signal: life.signal,
    health,
    param: route?.match[1] ? Number(route.match[1]) : null,
    title(text) {
      document.title = text === "Overview" ? "Nightglass" : `${text} · Nightglass`;
    },
    // Tasks get the signal through the API calls, so leaving a page also ends its requests.
    poll(task, pause) {
      const p = poll(task, pause);
      polls.push(p);
      return p;
    },
    onLeave: (cleanup) => cleanups.push(cleanup),
  };
  current = {
    refresh: () => polls.forEach((p) => p.now()),
    leave() {
      life.abort();
      polls.forEach((p) => p.stop());
      cleanups.forEach((cleanup) => cleanup());
    },
  };
  for (const link of document.querySelectorAll("nav a")) {
    const target = link.getAttribute("href").slice(1);
    const here = target === "/" ? path === "/" : path === target || path.startsWith(`${target}/`);
    if (here) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  const root = h("div", {});
  replace(main, root);
  if (route) {
    page.title(route.title);
    route.view(root, page);
  } else {
    page.title("Not found");
    replace(
      root,
      h("h1", { tabindex: "-1" }, "This page does not exist"),
      button("Go to the overview", () => {
        location.hash = "#/";
      }),
    );
  }
  return root;
}

window.addEventListener("hashchange", () => {
  open().querySelector("h1")?.focus({ preventScroll: true });
  window.scrollTo(0, 0);
});
document.getElementById("skip").addEventListener("click", () => {
  main.querySelector("h1")?.focus();
});
open();
