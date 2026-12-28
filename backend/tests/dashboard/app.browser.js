// The whole app in this page, with a made-up API, events and video. Only run.html runs this.
import assert from "node:assert/strict";
import { test } from "node:test";

// ---- What the app talks to

const world = { api: true, database: true, runtime: true, frames: true, hangs: false, quiet: false, events: true, pipelines: [], cameras: [], models: [], extensions: [], tokens: [], score: null, calls: [], sent: [] };
const sockets = [];
const peers = [];
const timers = new Set();
let ids = 100;

const now = () => new Date().toISOString();
const refuse = (status, code, message) => ({ status, body: { error: { code, message, details: {} } } });

function answer(method, path, body) {
  if (!world.database) return refuse(503, "database_unavailable", "The database is not available.");
  if (path === "/health/ready") return { body: { version: "9.8.7", database: "available", triton: "available", runtime: world.runtime ? "available" : "unavailable" } };
  const [table, id, action] = path.replace("/api/v1/", "").split("/");
  if (table === "session") return { body: { state: "logged_in", name: "Admin" } };
  if (table === "account") return body.old_password === "wrong" ? refuse(401, "wrong_login", "The name or the password is not right.") : { body: null };
  if (table === "tokens" && method === "POST") {
    const token = { id: (ids += 1), created_at: now(), expires_at: null, last_used_at: null, ...body };
    world.tokens.push(token);
    return { body: { ...token, token: "cv_example" } };
  }
  if (table === "tokens" && method === "DELETE") world.tokens = world.tokens.filter((t) => t.id !== Number(id));
  if (!id || table === "tokens") return { body: world[table] };
  const pipeline = world.pipelines.find((p) => p.id === Number(id));
  if (action === "metrics") {
    return { body: { fps_per_camera: { 1: 25 }, avg_inference_latency_ms: 20, frames_dropped: 3, pipeline_uptime_seconds: 60, display_min_score: world.score } };
  }
  if (action === "display") {
    world.sent.push(body.min_score);
    if (world.runtime) world.score = body.min_score;
    return world.runtime ? { body } : refuse(503, "runtime_unavailable", "The video runtime cannot be reached.");
  }
  if (action === "start" && !world.runtime) {
    if (!world.quiet) Object.assign(pipeline, { state: "ERROR", last_error: "The video runtime cannot be reached." });
    return refuse(503, "runtime_unavailable", "The video runtime cannot be reached. It runs only with the Compose profile 'gpu'.");
  }
  pipeline.state = { start: "STARTING", stop: "STOPPED" }[action];
  return { body: { ...pipeline } };
}

window.fetch = async (url, { method = "GET", body } = {}) => {
  const { pathname } = new URL(url, location.href);
  world.calls.push(`${method} ${pathname}`);
  if (pathname.startsWith("/preview/")) {
    return new Response(method === "POST" ? "answer" : null, { status: method === "POST" ? 201 : 200, headers: { Location: `/preview/1/whep/${peers.length}` } });
  }
  if (world.hangs && pathname.endsWith("/metrics")) return new Promise(() => {});
  if (!world.api) throw new TypeError("Failed to fetch");
  const { status = 200, body: value } = answer(method, pathname, body && JSON.parse(body));
  return new Response(JSON.stringify(value), { status });
};

window.WebSocket = class {
  constructor(url) {
    Object.assign(this, { id: Number(/pipelines\/(\d+)/.exec(url)[1]), closed: false });
    sockets.push(this);
    setTimeout(() => world.events && this.onopen?.(), 0);
  }
  close() {
    this.closed = true;
  }
};

window.RTCPeerConnection = class {
  iceGatheringState = "complete";
  closed = false;
  constructor() {
    peers.push(this);
  }
  addTransceiver() {}
  async createOffer() {
    return { type: "offer", sdp: "offer" };
  }
  async setLocalDescription(description) {
    this.localDescription = description;
  }
  async setRemoteDescription() {
    this.ontrack({ track: null, streams: [new MediaStream()] });
  }
  close() {
    this.closed = true;
  }
};

let lastFrame = 1;
HTMLVideoElement.prototype.getVideoPlaybackQuality = () => {
  if (world.frames) lastFrame += 1;
  return { totalVideoFrames: lastFrame };
};
Object.defineProperty(document, "hidden", { configurable: true, get: () => false });
const { setInterval, clearInterval } = window;
window.setInterval = (...args) => {
  const timer = setInterval.apply(window, args);
  timers.add(timer);
  return timer;
};
window.clearInterval = (timer) => {
  timers.delete(timer);
  clearInterval.call(window, timer);
};

// ---- The app

const frame = document.createElement("div");
const element = (tag, props) => Object.assign(document.createElement(tag), props);
const nav = element("nav", { className: "main-nav" });
nav.append(element("a", { href: "#/" }), element("span", { id: "trouble" }));
frame.append(element("button", { id: "skip" }), nav, element("div", { id: "lost" }), element("main", { id: "main" }));
document.body.prepend(frame);
const main = document.getElementById("main");
location.hash = "#/system";
await import("../../app/dashboard/js/app.js");
const { aspectOf } = await import("../../app/dashboard/js/extension-kit.js");

const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
async function until(condition, ms = 8000) {
  const end = Date.now() + ms;
  while (!condition() && Date.now() < end) await pause(20);
  assert.ok(condition(), String(condition));
}
// Ask for everything at once, as when the page is shown again.
const refresh = () => document.dispatchEvent(new Event("visibilitychange"));
const $ = (selector) => main.querySelector(selector);
const all = (selector) => [...main.querySelectorAll(selector)];
const shows = (text) => () => main.innerText.includes(text);
const key = (name) => $(`[data-key="${name}"]`);
const calls = (text) => world.calls.filter((call) => call.includes(text)).length;

async function go(hash) {
  location.hash = hash;
  await until(() => (location.hash || "#/") === hash && $("h1"));
  await pause(20); // the event that opens the page
}

// One camera, one model and a new pipeline, away from the page that is tested.
async function begin(state, more = {}) {
  await go("#/system");
  Object.assign(world, { api: true, database: true, runtime: true, frames: true, hangs: false, quiet: false, events: true, score: 0.5, calls: [], sent: [] });
  world.cameras = [{ id: 1, name: "Entrance", rtsp_url: "rtsp://a", tags: null, enabled: true, status: "online", status_reason: null, checked_at: now() }];
  world.models = [{ id: 5, name: "Model", status: "available", classes: ["person"], labels_file: null }];
  ids += 1;
  const pipeline = { id: ids, name: `Pipeline ${ids}`, state, camera_ids: [1], model_id: 5, threshold: 0.5, tracker_enabled: true, infer_interval: 0, output_rtsp_port: 8601, width: 1280, height: 720, missing: [], last_error: null, started_at: now(), ...more };
  world.pipelines = [pipeline];
  const { store } = await import("../../app/dashboard/js/store.js");
  refresh();
  await until(() => store.pipelines?.[0]?.id === ids && store.error === null && store.reachable);
  return pipeline;
}
const change = async (what) => {
  Object.assign(world.pipelines[0], what);
  refresh();
  await pause(50);
};
const playing = () => $("video") && !$("video").classList.contains("covered");

// ---- Tests

test("the version is shown when the page is opened at System", async () => {
  await until(shows("CoreVision 9.8.7 by Apollume"));
});

test("a double click starts a pipeline and does not stop it again, and the reverse", async () => {
  const { id } = await begin("STOPPED");
  await go("#/pipelines");
  const button = () => key(`p:${id}:run`);
  await until(() => button()?.textContent === "Start");
  button().click();
  button().click();
  await until(() => button().textContent === "Stop");
  assert.equal(button().getAttribute("aria-disabled"), "true");
  button().click();
  assert.equal(calls("/stop"), 0);
  assert.equal(calls("/start"), 1);
  await until(() => !button().hasAttribute("aria-disabled"), 2500);
  button().click();
  await until(() => button().textContent === "Start");
  button().click();
  await pause(50);
  assert.equal(calls("/stop"), 1);
  assert.equal(calls("/start"), 1);
});

test("a start by keyboard from the live page moves the focus to the title of the picture", async () => {
  const { id } = await begin("STOPPED");
  await go("#/");
  await until(() => key(`p:${id}:run`));
  key(`p:${id}:run`).focus();
  key(`p:${id}:run`).click();
  await until(() => !$(".live").hidden);
  assert.equal(document.activeElement, $(".live h1"));
  assert.equal(document.activeElement.textContent, "Entrance");
});

test("one connection plays the picture, and it ends with the pipeline and with the page", async () => {
  await begin("RUNNING");
  const before = peers.length;
  await go("#/");
  await until(playing);
  assert.equal(peers.length, before + 1);
  await change({ state: "STOPPED" });
  await until(() => peers.at(-1).closed);
  await until(() => calls(`DELETE /preview/1/whep/${peers.length}`) === 1);
  assert.equal(playing(), false);

  await change({ state: "RUNNING", started_at: "2030-01-01T00:00:00Z" });
  await until(playing);
  assert.equal(peers.length, before + 2);
  await go("#/system");
  await until(() => peers.at(-1).closed);
  await until(() => calls(`DELETE /preview/1/whep/${peers.length}`) === 1);
});

test("an old picture is covered, and focus stays at Full screen", async () => {
  await begin("RUNNING");
  await go("#/");
  await until(playing);
  const full = all("button").find((b) => b.textContent === "Full screen");
  assert.equal(full.hidden, !document.fullscreenEnabled);
  full.hidden = false;
  full.focus();
  assert.equal(full.hasAttribute("aria-disabled"), false);
  world.frames = false;
  await until(() => !playing());
  assert.ok(shows("The picture stopped")());
  assert.equal(full.getAttribute("aria-disabled"), "true");
  assert.equal(document.activeElement, full);
});

test("the focus stays at the link to the pipeline when the state changes", async () => {
  const { id } = await begin("RUNNING");
  await go("#/");
  await until(playing);
  key(`line:${id}`).focus();
  world.cameras[0].status = "offline";
  refresh();
  await until(shows("No signal"));
  assert.equal(document.activeElement, key(`line:${id}`));
});

test("a page that was left has no timers any more", async () => {
  await begin("RUNNING");
  const before = timers.size;
  await go("#/");
  await until(playing);
  assert.equal(timers.size, before + 2);
  await go("#/system");
  assert.equal(timers.size, before);
});

test("an answer that comes after the live page was left opens no video", async () => {
  const { id } = await begin("STOPPED");
  await go("#/");
  await until(() => key(`p:${id}:run`));
  const open = peers.length;
  key(`p:${id}:run`).click();
  await go("#/system");
  await change({ state: "RUNNING" });
  await pause(1500);
  assert.equal(peers.length, open);
});

test("while the database is away, the picture goes on and the lists are called old", async () => {
  const { id } = await begin("RUNNING");
  await go(`#/live/${id}`);
  await until(playing);
  const open = peers.length;
  world.database = false;
  refresh();
  const lost = document.getElementById("lost");
  await until(() => lost.textContent !== "");
  assert.equal(lost.textContent, "The database does not answer. The lists may be old. Trying again by itself.");
  assert.equal(playing(), true);
  assert.equal(peers.length, open);
  assert.equal(peers.at(-1).closed, false);
  world.database = true;
  refresh();
  await until(() => lost.textContent === "");
});

for (const part of ["api", "database"]) {
  test(`the state of a pipeline is unknown and its measurements are dashes without the ${part}`, async () => {
    const { id } = await begin("RUNNING");
    await go(`#/pipelines/${id}`);
    await until(shows("20 ms"));
    Object.assign(world, { [part]: false, hangs: true });
    refresh();
    await until(shows("Unknown"));
    assert.equal(shows("20 ms")(), false);
    assert.ok(shows("–")());
  });
}

test("a slider that failed says so, until the picture is known again", async () => {
  await begin("RUNNING");
  await go("#/");
  await until(playing);
  world.runtime = false;
  const slider = $("#how-sure");
  assert.equal($("output"), null);
  slider.value = "80";
  slider.dispatchEvent(new Event("input"));
  await until(shows("The picture could not be changed. Move the slider again."));
  await until(shows("50% is the lowest for this pipeline."), 9000);
  assert.equal(slider.value, "50");
});

test("a failed start is said and shown in the same words, with the original in Details", async () => {
  const { id } = await begin("STOPPED");
  world.runtime = false;
  await go(`#/pipelines/${id}`);
  await until(() => key(`p:${id}:run`));
  key(`p:${id}:run`).click();
  await until(() => key(`p:${id}:run`).textContent === "Try again", 500); // at once
  const words = all(".note p").map((p) => p.textContent);
  assert.deepEqual(words, [
    "The video part of CoreVision does not answer. Open System. When Video says Working, press Try again.",
    "The video runtime cannot be reached.",
  ]);
  await until(() => document.getElementById("announce").textContent === words[0]);
  assert.equal($(".note details").open, false);
});

test("an address of a pipeline that does not exist shows no other one", async () => {
  await begin("RUNNING");
  await go("#/live/99");
  await until(shows("This pipeline does not exist."));
  assert.equal($(".live").hidden, true);
});

test("a deleted pipeline that was not asked for makes room for the next", async () => {
  await begin("RUNNING");
  await go("#/");
  await until(playing);
  world.pipelines = [{ ...world.pipelines[0], id: (ids += 1), name: "Other" }];
  refresh();
  await until(() => $(".live-line a")?.textContent === "Other");
});

test("objects of two runs are kept apart", async () => {
  const { id } = await begin("RUNNING");
  await go("#/");
  const socket = () => sockets.filter((s) => s.id === id).at(-1);
  await until(() => socket());
  await pause(20);
  let time = Date.now() / 1000 - 60;
  const see = () => {
    time += 0.04;
    const detections = [{ class: "person", score: 0.9, track_id: 1, xyxy: [0, 0, 1, 1] }];
    socket().onmessage({ data: JSON.stringify({ pipeline_id: id, camera_id: 1, ts: time, frame_id: 1, detections }) });
  };
  const rows = async () => {
    await pause(600); // the list is drawn twice a second
    return all(".seen li").length;
  };
  see();
  see();
  assert.equal(await rows(), 1);
  await change({ started_at: "2030-01-01T00:00:00Z" }); // noticed by the state
  see();
  assert.equal(await rows(), 2);
  const old = socket();
  old.onclose({ code: 4001, reason: "new run" }); // noticed by the connection
  assert.ok(socket() !== old);
  await pause(20);
  see();
  assert.equal(await rows(), 3);
  await change({ started_at: "2030-01-02T00:00:00Z" }); // the same run, now known by the state too
  see();
  assert.equal(await rows(), 3);
});

test("a list of events that is cut says so, and the kinds reach the rest", async () => {
  const first = await begin("RUNNING");
  ids += 1;
  world.pipelines = [first, { ...first, id: ids, name: `Pipeline ${ids}` }];
  refresh();
  const socket = (id) => sockets.filter((s) => s.id === id).at(-1);
  await until(() => socket(ids));
  await go("#/events");
  const time = Date.now() / 1000 - 60;
  const see = (id, kind, count, start) => {
    const detections = Array.from({ length: count }, (_, i) => ({ class: kind, score: 0.9, track_id: start + i, xyxy: [0, 0, 1, 1] }));
    socket(id).onmessage({ data: JSON.stringify({ pipeline_id: id, camera_id: 1, ts: time + start / 1000, frame_id: start, detections }) });
  };
  const rows = () => all("table.events tbody tr").length;
  see(first.id, "person", 150, 1);
  await until(() => rows() === 150);
  assert.equal(shows("are shown")(), false);
  see(ids, "car", 120, 1000);
  await until(shows("The newest 200 of 270 are shown. Choose a kind or a camera to see others."));
  assert.equal(rows(), 200);
  assert.ok(shows("up to the newest 200 of each pipeline")());
  all(".pills button").find((b) => b.textContent.startsWith("Person")).click();
  assert.equal(rows(), 150);
  assert.equal(shows("are shown")(), false);
});

test("a camera whose events stop has no signal, and a new run begins without that", async () => {
  const { id } = await begin("RUNNING");
  await go("#/");
  await until(playing);
  const socket = sockets.filter((s) => s.id === id).at(-1);
  assert.equal(aspectOf(id, 1), null);
  socket.onmessage({ data: JSON.stringify({ pipeline_id: id, camera_id: 1, ts: Date.now() / 1000, frame_id: 1, frame_width: 800, frame_height: 600, detections: [] }) });
  assert.equal(aspectOf(id, 1), 800 / 600);
  await pause(1000);
  assert.equal(playing(), true);
  await until(shows("No signal"));
  assert.equal(playing(), false);
  socket.onclose({ code: 4001, reason: "new run" });
  await until(playing);
});

test("a run that begins is connecting, then live, without a false alarm", async () => {
  const { id } = await begin("STARTING", { started_at: null });
  await go("#/");
  const camera = (what) => Object.assign(world.cameras[0], what);
  camera({ status: "offline", status_reason: "no video received" });
  await change({ state: "RUNNING", started_at: now() });
  await until(shows("Connecting"));
  await pause(3000);
  assert.equal(shows("No signal")(), false);
  assert.equal(playing(), false);
  // The first event, before the list of cameras knows it.
  sockets.filter((s) => s.id === id).at(-1).onmessage({ data: JSON.stringify({ pipeline_id: id, camera_id: 1, ts: Date.now() / 1000, frame_id: 1, detections: [] }) });
  await until(playing, 1500);
});

test("a camera that sends nothing after a run began has no signal, and a wrong password is said at once", async () => {
  await begin("STARTING", { started_at: null });
  await go("#/");
  Object.assign(world.cameras[0], { status: "offline", status_reason: "no video received" });
  await change({ state: "RUNNING", started_at: now() });
  await until(shows("Connecting"));
  Object.assign(world.cameras[0], { status_reason: "wrong user name or password" });
  refresh();
  await until(shows("It refuses the user name or password."), 1500);
  Object.assign(world.cameras[0], { status_reason: "no video received" });
  refresh();
  await until(shows("Connecting"));
  await until(shows("It answers, but sends no video."), 14000);
});

test("a camera that no running pipeline uses is only as it was when last checked", async () => {
  await begin("RUNNING");
  world.cameras[0].checked_at = new Date(Date.now() - 45 * 60000).toISOString();
  await go("#/cameras");
  await until(() => $(".row .status")?.textContent === "Online");
  assert.equal(shows("Last check")(), false);
  await change({ state: "STOPPED" });
  await until(shows("Online when last checked, 45 minutes ago"));
  assert.ok(key("c:1:check"));
});

test("after the first camera the page leads to a model and to a pipeline", async () => {
  await begin("STOPPED");
  world.pipelines = [];
  await go("#/cameras");
  refresh();
  await until(() => key("next")?.textContent === "Next: create a pipeline");
  assert.equal(key("next").getAttribute("href"), "#/pipelines");
});

test("a part that does not work is counted at System", async () => {
  await begin("STOPPED");
  world.runtime = false;
  refresh();
  await until(() => document.getElementById("trouble").textContent.includes(": 1 not working"), 12000);
});

test("a page that was left is not drawn again when a button has rested", async () => {
  const { id, name } = await begin("STOPPED");
  await go(`#/pipelines/${id}`);
  await until(() => key(`p:${id}:run`));
  key(`p:${id}:run`).click();
  await until(() => key(`p:${id}:run`).textContent === "Stop");
  assert.ok(document.title.startsWith(name));
  await go("#/system");
  const { title } = document;
  await pause(1300);
  assert.equal(document.title, title);
});

for (const part of ["api", "database"]) {
  test(`a stopped pipeline is not called stopped without the ${part}`, async () => {
    const { id, name } = await begin("STOPPED");
    world.pipelines.push({ ...world.pipelines[0], id: id + 1000, name: "Second", state: "STARTING" });
    refresh();
    await go(`#/live/${id}`);
    await until(shows(`${name} (stopped)`));
    assert.equal($(".screen-title").textContent, "Stopped");
    world[part] = false;
    refresh();
    await until(shows("CoreVision cannot read the state now."));
    assert.equal(main.textContent.toLowerCase().includes("stopped"), false);
    assert.deepEqual(all("#pipeline-choice option").map((o) => o.textContent), ["Second", name]);
  });

  test(`an error about the ${part} goes away when it is back, and the button rests after it`, async () => {
    const { id } = await begin("STOPPED");
    await go(`#/pipelines/${id}`);
    await until(() => key(`p:${id}:run`));
    const button = () => key(`p:${id}:run`);
    world[part] = false;
    button().click();
    const words = part === "api" ? "Check that it is running, then try again." : "The database is not available.";
    await until(shows(words));
    assert.equal(button().getAttribute("aria-disabled"), "true");
    button().click();
    assert.equal(calls("/start"), 1);
    await pause(3300);
    assert.ok(shows(words)());
    world[part] = true;
    refresh();
    await until(() => !shows(words)());
  });
}

test("an error that says something else stays", async () => {
  const { id } = await begin("STOPPED");
  await go(`#/pipelines/${id}`);
  await until(() => key(`p:${id}:run`));
  world.runtime = false;
  world.quiet = true; // the pipeline does not keep the reason
  key(`p:${id}:run`).click();
  const note = () => $(".note p")?.textContent;
  await until(note);
  const words = note();
  await pause(3500);
  refresh();
  await pause(50);
  assert.equal(note(), words);
});

test("a lost connection does not call the cameras silent", async () => {
  const { id } = await begin("RUNNING");
  await go("#/");
  await until(playing);
  const socket = sockets.filter((s) => s.id === id).at(-1);
  socket.onmessage({ data: JSON.stringify({ pipeline_id: id, camera_id: 1, ts: Date.now() / 1000, frame_id: 1, detections: [] }) });
  world.events = false;
  socket.onclose({ code: 1006, reason: "" });
  await until(shows("The connection is lost"));
  await pause(5000);
  assert.equal(shows("No signal")(), false);
  assert.equal(playing(), true);
  await until(() => sockets.filter((s) => s.id === id).at(-1) !== socket);
  world.events = true;
  sockets.filter((s) => s.id === id).at(-1).onopen(); // the first event may come a moment later
  await pause(1500);
  assert.equal(shows("No signal")(), false);
  assert.equal(playing(), true);
});

test("a slider that works again takes its complaint back", async () => {
  await begin("RUNNING");
  await go("#/");
  await until(playing);
  const slider = $("#how-sure");
  const move = (value) => {
    slider.value = value;
    slider.dispatchEvent(new Event("input"));
  };
  world.runtime = false;
  move("80");
  await until(shows("Move the slider again."));
  world.runtime = true;
  world.hangs = true; // so that the measurements do not say it
  move("81");
  await until(() => world.sent.at(-1) === 0.81);
  await until(() => !shows("Move the slider again.")(), 1000);
});

test("an extension adds a link, pages and a part of the live page", async () => {
  const { error } = console;
  const written = [];
  console.error = (...what) => written.push(what.map(String).join(" "));
  await begin("RUNNING");
  await go("#/");
  await until(playing);
  const link = () => document.querySelector('nav a[href="#/notes"]');
  assert.equal(link(), null);
  world.extensions = [
    { name: "notes", version: "1.0", state: "active", problem: null, script: "/tests/example_extension/dashboard/extension.js" },
    { name: "other", version: null, state: "failed", problem: "It could not be loaded.", script: null },
    { name: "gone", version: "1", state: "active", problem: null, script: "/tests/no-such-script.js" },
  ];
  refresh();
  await until(link);
  await until(() => $(".frame .example-over")?.textContent === "Entrance");
  assert.ok(shows("Entrance, seen by the example")());
  assert.equal(document.querySelectorAll(".example-over").length, 1);
  assert.deepEqual([...document.querySelectorAll(".live-head button")].map((b) => b.textContent), ["Example", "Full screen"]);
  document.querySelector(".live-head button").click();
  assert.ok($(".example-below.used"));

  await go("#/notes");
  await until(shows("Made by the example"));
  assert.equal(link().getAttribute("aria-current"), "page");
  await go("#/notes/broken");
  await until(shows("This page of an extension does not work."));
  await go("#/notes/leaves-badly");
  await until(shows("Leaves badly"));
  await go("#/nothing/here");
  await until(shows("This page does not exist"));
  await go("#/system");
  await until(shows("Extension: other"));
  assert.ok(shows("It could not be loaded.")());
  assert.ok(shows("Its pages could not be loaded.")());
  await go("#/");
  await until(playing);
  await until(() => $(".example-below"));
  world.extensions = [];
  console.error = error;
  assert.equal(written.length, 3, written.join("; ")); // no script, a broken page, and one that leaves badly
});

test("the account page: tokens and the password", async () => {
  await go("#/account");
  await until(shows("You are logged in as Admin."));
  await until(shows("No tokens"));
  const dialog = () => document.querySelector("dialog[open]");
  const fill = async (values) => {
    for (const [name, value] of Object.entries(values)) dialog().querySelector(`[name="${name}"]`).value = value;
    dialog().querySelector("[type=submit]").click();
    await pause(30);
  };
  key("add").click();
  await fill({ name: "Prometheus" });
  await until(() => dialog()?.querySelector("input[readonly]")?.value === "cv_example");
  dialog().querySelector("button").click();
  await until(shows("Can only look"));
  assert.equal(document.body.innerText.includes("cv_example"), false);
  key(`t:${world.tokens[0].id}:remove`).click();
  await fill({});
  await until(shows("No tokens"));

  key("password").click();
  await fill({ old_password: "wrong", new_password: "four plain small words", again: "four plain small words" });
  await until(() => dialog().innerText.includes("not right"));
  await fill({ old_password: "right" });
  await until(() => !dialog());
  await go("#/");
});
