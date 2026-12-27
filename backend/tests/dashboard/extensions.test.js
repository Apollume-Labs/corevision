import assert from "node:assert/strict";
import { test } from "node:test";
import { createExtensions } from "../../app/dashboard/js/extensions.js";

const quiet = async (work) => {
  const { error } = console;
  console.error = () => {};
  try {
    return await work();
  } finally {
    console.error = error;
  }
};
const entry = (name, more = {}) => ({ name, version: "1", state: "active", problem: null, script: `${name}.js`, ...more });
const page = () => {};
const withParts = (answer, scripts, loads = []) =>
  createExtensions({
    kit: { hello: 1 },
    list: async () => answer.now,
    load: async (script) => {
      loads.push(script);
      if (!scripts[script]) throw new TypeError("Failed to fetch");
      return { default: scripts[script] };
    },
  });

test("nothing is known at first, and nothing is there without extensions", async () => {
  const extensions = withParts({ now: [] }, {});
  assert.equal(extensions.waits(), true);
  assert.deepEqual(extensions.items(), []);
  await extensions.read();
  assert.equal(extensions.waits(), false);
  assert.deepEqual([extensions.routes(), extensions.navigation(), extensions.liveLayers(), extensions.items()], [[], [], [], []]);
});

test("a script gets the kit and is loaded once", async () => {
  const loads = [];
  let given = null;
  const make = (kit) => {
    given = kit;
    return { navigation: [{ label: "Notes", address: "/notes" }], routes: [["/notes", page, "Notes"]], liveLayer: page };
  };
  const extensions = withParts({ now: [entry("notes")] }, { "notes.js": make }, loads);
  let told = 0;
  const leave = extensions.subscribe(() => (told += 1));
  await extensions.read();
  await extensions.read();
  leave();
  await extensions.read();
  assert.equal(told, 2);
  assert.deepEqual(loads, ["notes.js"]);
  assert.deepEqual(given, { hello: 1 });
  assert.equal(extensions.routes().length, 1);
  assert.equal(extensions.navigation()[0].address, "/notes");
  const [part] = extensions.liveLayers();
  assert.equal(extensions.liveLayers(new Map([[part, {}]])).length, 0);
  assert.equal(extensions.items()[0].tone, "ok");
});

test("one that is broken is named and the others work", async () => {
  const scripts = {
    "throws.js": () => {
      throw new Error("broken");
    },
    "link.js": () => ({ navigation: [{ label: "Elsewhere", address: "https://example.com" }] }),
    "route.js": () => ({ routes: [["(", page, "Bad pattern"]] }),
    "nothing.js": () => undefined,
    "good.js": () => ({}),
  };
  const names = ["throws", "link", "route", "nothing", "missing", "good"];
  const extensions = withParts({ now: names.map((name) => entry(name)) }, scripts);
  await quiet(() => extensions.read());
  assert.deepEqual(extensions.items().map((item) => item.tone), ["bad", "bad", "bad", "bad", "bad", "ok"]);
  assert.deepEqual(extensions.navigation(), []);
});

test("a script that could not be fetched is tried again", async () => {
  const scripts = {};
  const extensions = withParts({ now: [entry("late")] }, scripts);
  await quiet(() => extensions.read());
  assert.equal(extensions.items()[0].tone, "bad");
  scripts["late.js"] = () => ({ routes: [["/late", page, "Late"]] });
  await extensions.read();
  assert.equal(extensions.items()[0].tone, "ok");
  assert.equal(extensions.routes().length, 1);
});

test("a script that came but is broken is not run again and again", async () => {
  let runs = 0;
  const extensions = withParts({ now: [entry("bad")] }, { "bad.js": () => { runs += 1; throw new Error("broken"); } });
  await quiet(() => extensions.read());
  await quiet(() => extensions.read());
  assert.equal(runs, 1);
  assert.equal(extensions.items()[0].tone, "bad");
});

test("a script that never finishes does not hide the others, and may still come", async () => {
  const good = { default: () => ({ routes: [["/good", page, "Good"]] }) };
  let slow = new Promise(() => {});
  const extensions = createExtensions({
    kit: {},
    patience: 20,
    list: async () => [entry("slow"), entry("good"), entry("old", { state: "failed", problem: "Too old.", script: null })],
    load: (script) => (script === "slow.js" ? slow : Promise.resolve(good)),
  });
  await quiet(() => extensions.read());
  assert.deepEqual(extensions.items().map((item) => item.tone), ["bad", "ok", "bad"]);
  assert.equal(extensions.routes().length, 1);
  slow = Promise.resolve(good);
  await extensions.read();
  assert.equal(extensions.items()[0].tone, "ok");
});

test("a listener that fails keeps the news from nobody", async () => {
  const extensions = withParts({ now: [] }, {});
  let told = 0;
  extensions.subscribe(() => { throw new Error("broken"); });
  extensions.subscribe(() => (told += 1));
  await quiet(() => extensions.read());
  assert.equal(told, 1);
});

test("the state of the server comes first", async () => {
  const answer = { now: [entry("a", { state: "starting", script: null }), entry("b", { state: "failed", problem: "Too old.", script: null })] };
  const extensions = withParts(answer, { "a.js": () => ({}) });
  await extensions.read();
  assert.equal(extensions.waits(), true);
  assert.deepEqual(extensions.items().map(({ label, note }) => [label, note]), [["Starting", null], ["Not used", "Too old."]]);
  answer.now = [entry("a")];
  await extensions.read();
  assert.equal(extensions.waits(), false);
  assert.equal(extensions.items()[0].label, "Working");
});
