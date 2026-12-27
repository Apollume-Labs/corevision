import { api, lastAnswerAt, onReach } from "./api.js";
import { h, replace, setText } from "./dom.js";
import { clock } from "./format.js";
import { createPage } from "./page.js";
import { poll } from "./poll.js";
import { systemHealth } from "./status.js";
import { button, closeDialogs } from "./widgets.js";
import { startFeed } from "./feed.js";
import { store, subscribe } from "./store.js";
import cameras from "./views/cameras.js";
import events from "./views/events.js";
import live from "./views/live.js";
import models from "./views/models.js";
import pipeline from "./views/pipeline.js";
import pipelines from "./views/pipelines.js";
import system from "./views/system.js";

const main = document.getElementById("main");
const NUMBER = String.raw`([1-9]\d{0,9})`;
const ROUTES = [
  ["/", live, "Live"],
  [`/live/${NUMBER}(?:/${NUMBER})?`, live, "Live"],
  ["/pipelines", pipelines, "Pipelines"],
  [`/pipelines/${NUMBER}`, pipeline, "Pipeline"],
  ["/events", events, "Events"],
  ["/cameras", cameras, "Cameras"],
  ["/models", models, "Models"],
  ["/system", system, "System"],
];

// Health, asked slowly: with Triton gone the answer takes seconds.
const health = {
  ready: null,
  error: null,
  reachable: null,
  version: null,
  listeners: new Set(),
  items: () => systemHealth(health),
  subscribe(listener) {
    health.listeners.add(listener);
    listener();
    return () => health.listeners.delete(listener);
  },
};

function healthChanged() {
  const bad = health.items().filter((item) => item.tone === "bad").length;
  const trouble = document.getElementById("trouble");
  trouble.className = bad > 0 ? "trouble" : "";
  replace(trouble, bad > 0 && [h("span", { class: "if-wide" }, `: ${bad} not working`), h("span", { class: "if-narrow", "aria-hidden": "true" }, ": problem")]);
  tellHealth();
}
const tellHealth = () => health.listeners.forEach((listener) => listener());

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
    health.version = (await api.health()).version;
    tellHealth();
  } catch {
    // Read again when the API is back.
  }
}

// What is old on this page, and why. Nothing when all is well, or when a page shows the error itself.
function oldness() {
  if (store.reachable === false) {
    const at = lastAnswerAt();
    return at
      ? `Nightglass does not answer. Everything except the live picture is from ${clock(at)}. Connecting again by itself.`
      : "Nightglass does not answer. Connecting again by itself.";
  }
  if (!store.error || !store.pipelines) return "";
  const why = store.error.code === "database_unavailable" ? "The database does not answer." : "The lists cannot be read.";
  return `${why} The lists may be old. Trying again by itself.`;
}
subscribe(() => setText(document.getElementById("lost"), oldness()));

let backAt = 0;
onReach((ok) => {
  const back = ok && health.reachable === false;
  health.reachable = ok;
  healthChanged();
  // Not again and again when only one address fails and the others answer.
  if (back && Date.now() - backAt > 2000) {
    backAt = Date.now();
    healthPoll.now();
    current?.refresh();
  }
  if (ok) readVersion();
});

let current = null;

function open() {
  current?.leave();
  closeDialogs();
  const path = location.hash.replace(/^#/, "") || "/";
  const route = ROUTES.map(([pattern, view, title]) => ({ match: new RegExp(`^${pattern}$`).exec(path), view, title })).find(
    (r) => r.match,
  );
  current = createPage({
    poll,
    health,
    params: route ? route.match.slice(1).filter(Boolean).map(Number) : [],
    title(text) {
      document.title = text === "Live" ? "Nightglass" : `${text} · Nightglass`;
    },
    navigate(address) {
      location.hash = address;
    },
  });
  const { page } = current;
  for (const link of document.querySelectorAll("nav a")) {
    const target = link.getAttribute("href").slice(1);
    const here = target === "/" ? path === "/" || path.startsWith("/live/") : path === target || path.startsWith(`${target}/`);
    if (here) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  const root = h("div", { class: "page" });
  replace(main, root);
  if (route) {
    page.title(route.title);
    route.view(root, page);
  } else {
    page.title("Not found");
    replace(
      root,
      h("h1", { tabindex: "-1" }, "This page does not exist"),
      button("Go to the live page", () => {
        location.hash = "#/";
      }),
    );
  }
  return root;
}

window.addEventListener("hashchange", () => {
  [...open().querySelectorAll("h1")].find((title) => title.offsetParent)?.focus({ preventScroll: true });
  window.scrollTo(0, 0);
});
document.getElementById("skip").addEventListener("click", () => {
  [...main.querySelectorAll("h1")].find((title) => title.offsetParent)?.focus();
});
open();
startFeed();
