import assert from "node:assert/strict";
import { test } from "node:test";

import { openStream, streamUrl } from "../../app/dashboard/js/stream.js";

function setup() {
  const sockets = [];
  const timers = [];
  const states = [];
  const events = [];
  let time = 0;
  class Socket {
    constructor(url) {
      this.url = url;
      sockets.push(this);
    }
    close() {
      this.closed = true;
    }
  }
  const runs = [];
  const stream = openStream(
    "ws://x",
    { onNewRun: () => runs.push(sockets.length), onEvent: (e) => events.push(e), onState: (s) => states.push(s) },
    { Socket, setTimer: (run, delay) => timers.push({ run, delay }), clearTimer: () => timers.splice(0), now: () => time, random: () => 0 },
  );
  const names = () => states.map((s) => s.state);
  return { runs, sockets, timers, states, events, stream, names, pass: (ms) => (time += ms) };
}

test("events are passed on, broken ones are not", () => {
  const { sockets, events } = setup();
  sockets[0].onopen();
  sockets[0].onmessage({ data: '{"a":1}' });
  sockets[0].onmessage({ data: "{" });
  assert.deepEqual(events, [{ a: 1 }]);
});

test("it waits longer after each failure, up to a limit", () => {
  const { sockets, timers } = setup();
  const delays = [];
  for (let i = 0; i < 7; i += 1) {
    sockets.at(-1).onclose({ code: 1006 });
    const { run, delay } = timers.pop();
    delays.push(delay);
    run();
  }
  assert.deepEqual(delays, [1000, 2000, 4000, 8000, 15000, 15000, 15000]);
});

test("a steady connection starts the waiting anew, a short one does not", () => {
  const { sockets, timers, pass } = setup();
  const fail = (lasted) => {
    sockets.at(-1).onopen();
    pass(lasted);
    sockets.at(-1).onclose({ code: 1006 });
    const { run, delay } = timers.pop();
    run();
    return delay;
  };
  assert.deepEqual([fail(100), fail(100), fail(60000)], [1000, 2000, 1000]);
});

test("a new run is told, and the connection comes back at once", () => {
  const { sockets, timers, runs, pass } = setup();
  pass(5000);
  sockets[0].onopen();
  sockets[0].onclose({ code: 4001 });
  assert.deepEqual([runs, sockets.length, timers.length], [[1], 2, 0]);
  sockets[1].onclose({ code: 4001 }); // again at once: wait like after any loss
  assert.deepEqual([runs.length, sockets.length, timers.length], [2, 2, 1]);
});

test("when the server answers again it does not wait any longer", () => {
  const { sockets, timers, stream } = setup();
  sockets[0].onclose({ code: 1006 });
  stream.now();
  assert.deepEqual([sockets.length, timers.length], [2, 0]);
  stream.now(); // connecting already
  assert.equal(sockets.length, 2);
});

test("a pipeline that does not exist is not asked for again", () => {
  const { sockets, timers, states } = setup();
  sockets[0].onclose({ code: 4404, reason: "Pipeline 9 does not exist." });
  assert.equal(timers.length, 0);
  assert.deepEqual([states.at(-1).state, states.at(-1).reason], ["refused", "Pipeline 9 does not exist."]);
});

test("after close nothing happens any more", () => {
  const { sockets, timers, stream, names, events } = setup();
  sockets[0].onopen();
  stream.close();
  sockets[0].onmessage({ data: "{}" });
  sockets[0].onclose({ code: 1000 });
  assert.equal(sockets[0].closed, true);
  assert.equal(timers.length + events.length, 0);
  assert.deepEqual(names(), ["connecting", "open", "closed"]);
});

test("close also ends the waiting for the next try", () => {
  const { sockets, timers, stream } = setup();
  sockets[0].onclose({ code: 1006 });
  stream.close();
  assert.equal(timers.length, 0);
});

test("the address follows the page", () => {
  assert.equal(streamUrl(4, { protocol: "https:", host: "a:1" }), "wss://a:1/ws/pipelines/4/events");
  assert.equal(streamUrl(4, { protocol: "http:", host: "a:1" }), "ws://a:1/ws/pipelines/4/events");
});
