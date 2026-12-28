// The whole app in this page, with a made-up API, events and video. Only run.html runs this.
import assert from "node:assert/strict";
import { test } from "node:test";

// ---- What the app talks to

const world = { api: true, database: true, runtime: true, frames: true, hangs: false, quiet: false, events: true, pipelines: [], cameras: [], models: [], extensions: [], tokens: [], score: null, follow: null, check: null, calm: false, calls: [], sent: [] };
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
  if (path.endsWith("/models/triton")) return { body: ["parts"] };
  if (path.endsWith("/models/check")) return { body: { status: "available", model_classes: null, classes: null, matches: null, ...world.check } };
  if (method === "POST" && !id && table !== "tokens") {
    if (table === "models" && world.check?.matches === false) return refuse(422, "classes_do_not_match", "The model tells 3 classes apart, but the labels file has 80 names.");
    const made = { id: (ids += 1), created_at: now(), missing: [], last_error: null, started_at: null, output_rtsp_port: 8602, state: "CREATED", status: "available", ...body };
    world[table].push(made);
    return { body: { ...made } };
  }
  if (!id || table === "tokens") return { body: world[table] };
  const pipeline = world.pipelines.find((p) => p.id === Number(id));
  if (action === "metrics") {
    return { body: { fps_per_camera: { 1: 25 }, avg_inference_latency_ms: 20, frames_dropped: 3, pipeline_uptime_seconds: 60, display_min_score: world.score, display_follow: world.follow } };
  }
  if (action === "display") {
    world.sent.push(body);
    if (world.runtime) Object.assign(world, { score: body.min_score ?? world.score, follow: "follow" in body ? body.follow : world.follow });
    return world.runtime ? { body: { min_score: world.score, follow: world.follow } } : refuse(503, "runtime_unavailable", "The video runtime cannot be reached.");
  }
  if (action === "start" && !world.runtime) {
    if (!world.quiet) Object.assign(pipeline, { state: "ERROR", last_error: "The video runtime cannot be reached." });
    return refuse(503, "runtime_unavailable", "The video runtime cannot be reached. It runs only with the Compose profile 'gpu'.");
  }
  pipeline.state = { start: "STARTING", stop: "STOPPED" }[action];
  return { body: { ...pipeline } };
}

const shell = await (await fetch("../../app/dashboard/index.html")).text();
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
// Whether this computer asks for less motion must not decide what is tested.
const { matchMedia } = window;
window.matchMedia = (query) => (query.includes("reduced-motion") ? { matches: world.calm } : matchMedia.call(window, query));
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

// The real page around it, without its script and without the place that run.html has already.
const page = new DOMParser().parseFromString(shell, "text/html");
const frame = document.createElement("div");
frame.append(...[...page.body.children].filter((part) => part.id !== "announce"));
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
  Object.assign(world, { api: true, database: true, runtime: true, frames: true, hangs: false, quiet: false, events: true, score: 0.5, follow: null, check: null, calm: false, calls: [], sent: [] });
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
const live = () => `#/live/${world.pipelines[0].id}`;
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
  await go(live());
  await until(() => key(`p:${id}:run`));
  key(`p:${id}:run`).focus();
  key(`p:${id}:run`).click();
  await until(shows("Starting"));
  await until(() => document.activeElement === $(".live h1"));
  assert.equal(document.activeElement.textContent, `Pipeline ${id}`);
});

test("one connection plays the picture, and it ends with the pipeline and with the page", async () => {
  await begin("RUNNING");
  const before = peers.length;
  await go(live());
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
  await go(live());
  await until(playing);
  const full = $("[aria-label='Full screen']");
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

test("the focus stays at the link to the settings when the state changes", async () => {
  await begin("RUNNING");
  await go(live());
  await until(playing);
  const settings = () => $("[aria-label='Settings of this scenario']");
  settings().focus();
  world.cameras[0].status = "offline";
  refresh();
  await until(shows("no signal"));
  assert.equal(document.activeElement, settings());
});

test("with less motion the picture waits for Play", async () => {
  await begin("RUNNING");
  world.calm = true;
  const before = peers.length;
  await go(live());
  await until(shows("Paused"));
  await pause(300);
  assert.equal(peers.length, before);
  key("pause").click();
  await until(playing);
  assert.equal(key("pause").textContent, "Pause");
});

test("a page that was left has no timers any more", async () => {
  await begin("RUNNING");
  const before = timers.size;
  await go(live());
  await until(playing);
  assert.equal(timers.size, before + 2);
  await go("#/system");
  assert.equal(timers.size, before);
});

test("an answer that comes after the live page was left opens no video", async () => {
  const { id } = await begin("STOPPED");
  await go(live());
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
  await go(live());
  await until(playing);
  world.runtime = false;
  const slider = $("#how-sure");
  assert.equal($("output"), null);
  slider.value = "80";
  slider.dispatchEvent(new Event("input"));
  await until(shows("The picture could not be changed. Move the slider again."));
  await until(shows("50% is the lowest for this scenario."), 9000);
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
  await until(shows("This scenario does not exist."));
  assert.equal($(".live").hidden, true);
});

test("a scenario that was deleted elsewhere leaves the menu, and its page says so", async () => {
  await begin("RUNNING");
  await go(live());
  await until(playing);
  world.pipelines = [{ ...world.pipelines[0], id: (ids += 1), name: "Other" }];
  refresh();
  await until(shows("This scenario does not exist."));
  assert.deepEqual([...document.querySelectorAll("#scenarios .side-name")].map((n) => n.textContent), ["Other"]);
  assert.equal(peers.at(-1).closed, true);
});

test("objects of two runs are kept apart", async () => {
  const { id } = await begin("RUNNING");
  await go("#/events");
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
    await pause(1200); // the list is drawn once a second
    return all("table.events tbody tr").length;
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
  assert.ok(shows("up to the newest 200 of each scenario")());
  all(".pills button").find((b) => b.textContent.startsWith("Person")).click();
  assert.equal(rows(), 150);
  assert.equal(shows("are shown")(), false);
});

test("a camera whose events stop has no signal, and a new run begins without that", async () => {
  const { id } = await begin("RUNNING");
  await go(live());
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
  await go(live());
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
  await go(live());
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

test("after the first camera the page leads to a model and to a scenario", async () => {
  await begin("STOPPED");
  world.pipelines = [];
  await go("#/cameras");
  refresh();
  await until(() => key("next")?.textContent === "Next: create a scenario");
  assert.equal(key("next").getAttribute("href"), "#/new");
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
    await until(() => $(".screen-title")?.textContent === "Stopped");
    world[part] = false;
    refresh();
    await until(shows("CoreVision cannot read the state now."));
    assert.equal(main.textContent.toLowerCase().includes("stopped"), false);
    const menu = document.getElementById("scenarios");
    await until(() => !menu.textContent.toLowerCase().includes("stopped"));
    assert.deepEqual([...menu.querySelectorAll(".side-name")].map((n) => n.textContent), [name, "Second"]);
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
  await go(live());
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
  await go(live());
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
  await until(() => world.sent.at(-1)?.min_score === 0.81);
  await until(() => !shows("Move the slider again.")(), 1000);
});

// ---- What the pages of the design do

// An event of the pipeline that `begin` made. Objects are [class, score, number, box].
const see = (...objects) => {
  const { id } = world.pipelines[0];
  const detections = objects.map(([name, score, track_id, xyxy = [0, 0, 100, 100]]) => ({ class: name, score, track_id, xyxy }));
  const event = { pipeline_id: id, camera_id: 1, ts: Date.now() / 1000, frame_id: 1, frame_width: 1000, frame_height: 500, detections };
  sockets.filter((s) => s.id === id).at(-1).onmessage({ data: JSON.stringify(event) });
};
// Cameras that stop sending are called silent, so keep on.
async function whileSeeing(objects, condition) {
  await until(() => {
    see(...objects);
    return condition();
  });
}

test("the overview counts what is in view and says what needs somebody", async () => {
  const { id, name } = await begin("RUNNING");
  await go("#/");
  await until(shows(`${name} is running`));
  await whileSeeing([["box", 0.9, 1], ["box", 0.6, 2], ["bin", 0.4, 3]], () => $(".tile-count b")?.textContent === "2");
  assert.equal($(".tile-link").getAttribute("href"), `#/live/${id}`);
  Object.assign(world.cameras[0], { status: "offline", status_reason: "cannot connect" });
  refresh();
  await until(shows(`${name} needs you`));
  assert.ok(shows("No picture")());
  assert.equal(key("problem").getAttribute("href"), `#/live/${id}`);
  assert.equal(key(`p:${id}:run`), null, "a camera is missing, not the run");
});

// The made-up video has no size, so nothing would be drawn from it.
async function withVideoSize(run) {
  const sizes = ["videoWidth", "videoHeight"].map((name) => [name, Object.getOwnPropertyDescriptor(HTMLVideoElement.prototype, name)]);
  for (const [name] of sizes) Object.defineProperty(HTMLVideoElement.prototype, name, { configurable: true, get: () => 64 });
  try {
    await run();
  } finally {
    for (const [name, before] of sizes) Object.defineProperty(HTMLVideoElement.prototype, name, before);
  }
}

test("an object seen while Events is open gets its picture there", () =>
  withVideoSize(async () => {
    await begin("RUNNING");
    await go("#/events");
    await whileSeeing([["box", 0.9, 1]], () => $("table.events tbody canvas"));
    await go("#/account");
    assert.equal(peers.at(-1).closed, true);
  }));

test("with less motion the pictures of the overview stand still until Play", () => withVideoSize(async () => {
  await begin("RUNNING");
  await go("#/");
  await until(() => $(".tile.live canvas"));
  assert.equal(key("play").hidden, true);
  const { prototype } = CanvasRenderingContext2D;
  const { drawImage } = prototype;
  const drawn = new Map(); // canvas -> how often
  try {
    prototype.drawImage = function () {
      drawn.set(this.canvas, (drawn.get(this.canvas) ?? 0) + 1);
    };
    const times = () => drawn.get($(".tile.live canvas")) ?? 0;
    world.calm = true;
    await go("#/cameras");
    await go("#/");
    await until(() => times() === 1);
    assert.equal(key("play").hidden, false);
    await pause(1500); // the tile is built again when a picture of the camera is kept
    assert.equal(times(), 1);
    key("play").click();
    await until(() => times() > 3);
    assert.equal(key("play").textContent, "Pause");
  } finally {
    prototype.drawImage = drawImage;
  }
}));

test("an object is followed for everyone, by its button and by a click in the picture", async () => {
  await begin("RUNNING");
  await go(live());
  await until(playing);
  // The surest one is not the first from the left.
  const objects = [["bag", 0.6, 6, [0, 0, 100, 100]], ["box", 0.9, 7, [200, 0, 400, 200]], ["bin", 0.8, 8, [600, 100, 900, 400]]];
  await whileSeeing(objects, shows("Most sure now"));
  await whileSeeing(objects, () => key("follow")?.getAttribute("aria-disabled") !== "true");
  key("follow").click();
  await until(() => world.sent.length === 1);
  assert.deepEqual(world.sent[0], { follow: { camera_id: 1, track_id: 7 } });
  await whileSeeing(objects, shows("Followed, for everyone"));

  Object.assign($(".frame").style, { width: "1000px", height: "500px" }); // there is no style sheet here
  const click = () => {
    const box = $(".frame").getBoundingClientRect();
    $(".frame").dispatchEvent(new MouseEvent("click", { bubbles: true, clientX: box.left + box.width * 0.75, clientY: box.top + box.height / 2 }));
  };
  // The picture is a little behind the events, so what is clicked is what was seen before.
  await whileSeeing(objects, () => {
    click();
    return world.sent.length >= 2;
  });
  assert.deepEqual(world.sent[1], { follow: { camera_id: 1, track_id: 8 } });
  key("unfollow").click();
  await until(() => world.sent.at(-1).follow === null);
  assert.equal(key("unfollow").hidden, true);
});

test("an object that somebody else follows is shown here too", async () => {
  await begin("RUNNING");
  await go(live());
  await until(playing);
  world.follow = { camera_id: 1, track_id: 8 };
  await whileSeeing([["box", 0.9, 7], ["bin", 0.8, 8]], shows("Followed, for everyone"));
  assert.ok($(".object").textContent.includes("bin"));
  assert.equal(world.sent.length, 0);
});

test("the live page shows the event that a program gets", async () => {
  await begin("RUNNING");
  await go(live());
  await until(playing);
  await whileSeeing([["box", 0.91, 7, [10, 20, 110, 220]]], () => $("pre.code").textContent.includes("0.91"));
  const text = $("pre.code").textContent;
  for (const part of ['"class": "box"', '"track_id": 7', '"xyxy": [10, 20, 110, 220]', '"camera_id": 1']) assert.ok(text.includes(part), text);
});

test("a scenario is made from a camera and a model, and starts", async () => {
  await begin("STOPPED");
  await go("#/new");
  await until(() => $("form"));
  $("form [type=submit]").click();
  await pause(50);
  assert.equal(calls("POST /api/v1/pipelines"), 0, "it has no name and no camera");
  const name = $("[data-field=name] input") ?? $("form input[type=text]");
  name.value = "Goods entrance";
  $("form input[type=checkbox]").click();
  $("form [type=submit]").click();
  await until(() => location.hash.startsWith("#/live/"));
  const made = world.pipelines.at(-1);
  assert.deepEqual([made.name, made.camera_ids, made.model_id, made.state], ["Goods entrance", [1], 5, "STARTING"]);
});

test("a model whose names do not fit is not added, and the page says why", async () => {
  await begin("STOPPED");
  const names = Array.from({ length: 80 }, (_, i) => `kind ${i}`);
  world.check = { model_classes: 3, classes: names, matches: false };
  await go("#/models/add");
  const folder = () => $("form select");
  await until(() => folder()?.options.length > 1);
  folder().value = "parts";
  folder().dispatchEvent(new Event("change", { bubbles: true }));
  await until(() => /\b3\b/.test(main.innerText) && /\b80\b/.test(main.innerText));
  $("form [type=submit]").click();
  await pause(200);
  assert.equal(world.models.length, 1);
  assert.equal(location.hash, "#/models/add");
  world.check = { model_classes: 80, classes: names, matches: true };
  folder().dispatchEvent(new Event("change", { bubbles: true }));
  await until(() => main.innerText.includes("80 names"));
  $("form [type=submit]").click();
  await until(() => world.models.length === 2);
  await until(() => location.hash === "#/models");
});

test("Ctrl K finds a page by its words and opens it with Enter", async () => {
  await begin("STOPPED");
  const press = (target, name, more = {}) => target.dispatchEvent(new KeyboardEvent("keydown", { key: name, bubbles: true, cancelable: true, ...more }));
  press(document.body, "k", { ctrlKey: true });
  const dialog = document.querySelector("dialog.command[open]");
  assert.ok(dialog);
  const input = dialog.querySelector("input");
  input.value = "prometheus";
  input.dispatchEvent(new Event("input"));
  assert.deepEqual([...dialog.querySelectorAll("[role=option]")].map((o) => o.textContent), ["Connect"]);
  press(input, "Enter");
  await until(() => location.hash === "#/connect");
  await until(() => document.querySelector("dialog.command") === null);
  await until(shows("Connect"));
});

test("the look is changed and kept", async () => {
  const { chooseLook } = await import("../../app/dashboard/js/look.js");
  const root = document.documentElement;
  await go("#/account");
  chooseLook("light");
  assert.equal(root.dataset.look, "light");
  assert.equal(localStorage.getItem("corevision-look"), "light");
  chooseLook("dark");
  assert.equal(root.dataset.look, "dark");
  localStorage.removeItem("corevision-look");
});

// ---- Extensions and the account

test("an extension adds a link, pages and a part of the live page", async () => {
  const { error } = console;
  const written = [];
  console.error = (...what) => written.push(what.map(String).join(" "));
  await begin("RUNNING");
  await go(live());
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
  const buttons = all(".live-head button").filter((b) => b.offsetParent);
  assert.deepEqual(buttons.slice(0, 3).map((b) => b.textContent), ["Example", "Pause", "Stop"]);
  buttons[0].click();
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
  await go(live());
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
