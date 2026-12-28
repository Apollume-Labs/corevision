import assert from "node:assert/strict";
import { test } from "node:test";

import { createPlayer, webrtc } from "../../app/dashboard/js/player.js";
import { crop, inside, previewUrls, previewView, tiles, toScore } from "../../app/dashboard/js/preview.js";

test("tiles are placed as the runtime places them", () => {
  assert.deepEqual(tiles(1), [{ left: 0, top: 0, width: 100, height: 100 }]);
  assert.deepEqual(tiles(2).map((t) => [t.left, t.top]), [[0, 0], [50, 0]]);
  assert.deepEqual(tiles(3).map((t) => [t.left, t.top]), [[0, 0], [50, 0], [0, 50]]);
  assert.deepEqual(tiles(5).map((t) => t.left < 33 && t.top > 33), [false, false, false, true, false]);
  for (let n = 1; n <= 16; n += 1) {
    const side = 100 / Math.ceil(Math.sqrt(n));
    assert.ok(tiles(n).every((t) => t.width === side && t.height === side), `${n} keep the shape of the picture`);
  }
  assert.deepEqual(tiles(0), []);
});

test("the picture is only shown while the pipeline runs and frames arrive", () => {
  for (const state of ["CREATED", "STARTING", "RUNNING", "STOPPING", "STOPPED", "ERROR"]) {
    for (const player of ["connecting", "live", "stalled", "failed"]) {
      const view = previewView({ state, player });
      assert.equal(view.picture, state === "RUNNING" && player === "live", `${state} ${player}`);
      assert.ok(view.picture || view.title, `${state} ${player} needs words`);
    }
  }
});

test("the last picture of an offline camera is not shown", () => {
  const view = previewView({ state: "RUNNING", player: "live", offline: true });
  assert.deepEqual([view.picture, view.title], [false, "No signal"]);
  assert.equal(previewView({ state: "RUNNING", player: "live", offline: true, current: false }).title, "Unknown");
  assert.equal(previewView({ state: "STOPPED", player: "connecting", offline: true }).title, "Stopped");
});

test("a camera that has not sent anything yet is connecting", () => {
  assert.deepEqual(previewView({ state: "RUNNING", player: "live", waiting: true }), { picture: false, title: "Connecting", text: null });
  assert.equal(previewView({ state: "STOPPED", player: "live", waiting: true }).title, "Stopped");
});

test("no old state is shown as the state of now", () => {
  for (const state of ["CREATED", "STARTING", "STOPPING", "STOPPED", "ERROR"]) {
    const view = previewView({ state, player: "connecting", current: false });
    assert.deepEqual(view, { picture: false, title: "Unknown", text: "Nightglass cannot read the state now." });
  }
  assert.match(previewView({ state: "RUNNING", player: "failed" }).text, /^The pipeline runs/);
  assert.equal(previewView({ state: "RUNNING", player: "failed", current: false }).text, "The video does not reach this browser. Trying again.");
  assert.equal(previewView({ state: "RUNNING", player: "live", current: false }).picture, true);
});

test("one tile of the video fills the box", () => {
  const [, second, third] = tiles(4).map(crop);
  assert.deepEqual(crop(tiles(1)[0]), { width: "100%", height: "100%", left: "0%", top: "0%" });
  assert.deepEqual(second, { width: "200%", height: "200%", left: "-100%", top: "0%" });
  assert.deepEqual(third, { width: "200%", height: "200%", left: "0%", top: "-100%" });
});

test("nothing of the next camera is seen at the edge", () => {
  assert.deepEqual(inside(tiles(1)[0]), tiles(1)[0], "one camera has no neighbour");
  // The runtime makes tiles of whole pixels, and compression mixes the pixels next to an edge.
  for (const [width, height] of [[1280, 720], [480, 272]]) {
    for (const n of [2, 3, 5, 10]) {
      for (const tile of tiles(n)) {
        const cut = inside(tile);
        assert.ok(((cut.left - tile.left) * width) / 100 >= 1.5 && ((cut.top - tile.top) * height) / 100 >= 1, `${n} at ${width}`);
        assert.ok(Math.abs(cut.left + cut.width / 2 - tile.left - tile.width / 2) < 1e-9, "the middle stays");
        assert.equal(cut.width, cut.height, "the shape stays");
        assert.ok(cut.width > tile.width * 0.95, "hardly anything is lost");
      }
    }
  }
});

test("the slider never asks for less than the threshold of the pipeline", () => {
  assert.equal(toScore(33, 0.333), 0.333);
  assert.equal(toScore(34, 0.337), 0.337);
  assert.equal(toScore(70, 0.5), 0.7);
  assert.equal(toScore(100, 0.5), 1);
});

test("preview addresses", () => {
  assert.deepEqual(previewUrls(3, "http://h:8000/"), {
    webrtc: "http://h:8000/preview/3/whep",
    hls: "http://h:8000/preview/3/index.m3u8",
  });
});

// The player, with short times and a video that only counts frames.
const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const times = { firstFrame: 120, stall: 120, tick: 10, retry: [40] };

function setup(plan) {
  const video = { count: 0, moving: false };
  const states = [];
  const closed = [];
  const opened = [];
  const clock = setInterval(() => video.moving && (video.count += 1), 5);
  const transport = (name) => ({
    name,
    async open() {
      opened.push(name);
      const works = plan[name]?.shift();
      if (works === undefined) throw new Error("does not work");
      video.moving = works;
      return () => {
        video.moving = false;
        closed.push(name);
      };
    },
  });
  const player = createPlayer(video, [transport("webrtc"), transport("hls")], (s) => states.push(s.via ? `${s.state} ${s.via}` : s.state), {
    frames: (v) => v.count,
    isHidden: () => false,
    times,
  });
  return {
    video, states, opened, closed, player,
    async until(condition) {
      for (let i = 0; i < 300 && !condition(); i += 1) await pause(10);
      assert.ok(condition(), `states were ${states}`);
    },
    end() {
      player.close();
      clearInterval(clock);
    },
  };
}

test("WebRTC is used when it shows a picture", async () => {
  const t = setup({ webrtc: [true] });
  await t.until(() => t.states.includes("live webrtc"));
  assert.deepEqual(t.opened, ["webrtc"]);
  t.end();
});

test("HLS takes over when WebRTC connects but shows nothing", async () => {
  const t = setup({ webrtc: [false], hls: [true] });
  await t.until(() => t.states.includes("live hls"));
  assert.deepEqual(t.states, ["connecting", "live hls"]);
  assert.deepEqual(t.closed, ["webrtc"]);
  t.end();
});

test("a picture that stops is reported, and the player starts again", async () => {
  const t = setup({ webrtc: [true, true] });
  await t.until(() => t.states.includes("live webrtc"));
  t.video.moving = false;
  await t.until(() => t.states.filter((s) => s === "live webrtc").length === 2);
  assert.deepEqual(t.states, ["connecting", "live webrtc", "stalled", "live webrtc"]);
  t.end();
});

test("when nothing works it says so and keeps trying", async () => {
  const t = setup({});
  await t.until(() => t.opened.length >= 4);
  assert.deepEqual(t.states.slice(0, 2), ["connecting", "failed"]);
  t.end();
});

test("after close everything is closed and nothing is reported", async () => {
  const t = setup({ webrtc: [true] });
  await t.until(() => t.states.includes("live webrtc"));
  t.end();
  const before = t.states.length;
  await pause(200);
  assert.deepEqual(t.closed, ["webrtc"]);
  assert.equal(t.states.length, before);
});

test("a page that is left ends its live picture at once, and only one time", async () => {
  const page = new EventTarget();
  const ended = [];
  let left = 0;
  class Peer extends EventTarget {
    iceGatheringState = "complete";
    localDescription = { sdp: "offer" };
    addTransceiver() {}
    async createOffer() {}
    async setLocalDescription() {}
    async setRemoteDescription() {}
    close() {
      left += 1;
    }
  }
  const stubs = {
    RTCPeerConnection: Peer,
    addEventListener: page.addEventListener.bind(page),
    removeEventListener: page.removeEventListener.bind(page),
    fetch: async (address, { method, keepalive }) => {
      if (method === "DELETE") ended.push([address, keepalive]);
      return new Response("answer", { status: 201, headers: { Location: "/preview/1/whep/abc" } });
    },
  };
  const names = Object.keys(stubs);
  const before = names.map((name) => Object.getOwnPropertyDescriptor(globalThis, name));
  names.forEach((name) => Object.defineProperty(globalThis, name, { value: stubs[name], configurable: true, writable: true }));
  const open = () => webrtc("http://page.test/preview/1/whep").open({}, new AbortController().signal);
  const session = ["http://page.test/preview/1/whep/abc", true];
  try {
    await open();
    page.dispatchEvent(new Event("pagehide"));
    assert.deepEqual(ended, [session]);

    const close = await open();
    close();
    assert.deepEqual(ended, [session, session]);
    page.dispatchEvent(new Event("pagehide"));
    assert.deepEqual([ended.length, left], [2, 2], "a closed picture does not listen any more");
  } finally {
    names.forEach((name, i) => (before[i] ? Object.defineProperty(globalThis, name, before[i]) : delete globalThis[name]));
  }
});
