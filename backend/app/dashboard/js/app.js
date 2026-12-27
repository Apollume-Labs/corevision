import { api, lastAnswerAt, onReach } from "./api.js";
import { h, replace, setText } from "./dom.js";
import { clock } from "./format.js";
import { createPage } from "./page.js";
import { poll } from "./poll.js";
import { systemHealth } from "./status.js";
import { button, closeDialogs, loading } from "./widgets.js";
import { startFeed } from "./feed.js";
import * as kit from "./extension-kit.js";
import { createExtensions } from "./extensions.js";
import { store, subscribe } from "./store.js";
import { tell } from "./tell.js";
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

const extensions = createExtensions({ list: api.extensions, load: (script) => import(new URL(script, document.baseURI)), kit });

// Health, asked slowly: with Triton gone the answer takes seconds.
const health = {
  ready: null,
  error: null,
  reachable: null,
  version: null,
  listeners: new Set(),
  items: () => [...systemHealth(health), ...extensions.items()],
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
const tellHealth = () => tell(health.listeners);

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
    extensionPoll.now();
    current?.refresh();
  }
  if (ok) readVersion();
});

// Again and again until all have started: normally once.
const extensionPoll = poll(
  () => extensions.read().catch(() => {}),
  () => (extensions.waits() ? 3000 : 60000),
);
extensions.subscribe(() => {
  const nav = document.querySelector(".main-nav");
  for (const { label, address } of extensions.navigation()) {
    const href = `#${address}`;
    if (![...nav.children].some((link) => link.getAttribute("href") === href)) nav.append(h("a", { href }, label));
  }
  healthChanged();
  // Its page may be there now, or it is sure that there is none.
  if (waiting && (routeOf(address()) || !extensions.waits())) open();
});

let current = null;
let waiting = false; // for a page that an extension may bring

const address = () => location.hash.replace(/^#/, "") || "/";
const routeOf = (path) =>
  [...ROUTES, ...extensions.routes()].map(([pattern, view, title]) => ({ match: new RegExp(`^${pattern}$`).exec(path), view, title })).find((r) => r.match);

function open() {
  current?.leave();
  closeDialogs();
  const path = address();
  const route = routeOf(path);
  current = createPage({
    poll,
    health,
    extensions,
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
  waiting = !route && extensions.waits();
  if (route) {
    page.title(route.title);
    try {
      route.view(root, page);
    } catch (error) {
      if (ROUTES.some(([, view]) => view === route.view)) throw error;
      console.error(error);
      replace(root, h("h1", { tabindex: "-1" }, route.title), h("p", { class: "note bad" }, "This page of an extension does not work."));
    }
  } else if (waiting) {
    page.title("Loading");
    replace(root, h("h1", { tabindex: "-1" }, "Loading"), loading("Loading"));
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
