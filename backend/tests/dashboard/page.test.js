import assert from "node:assert/strict";
import { test } from "node:test";

import { createPage } from "../../app/dashboard/js/page.js";

function setup() {
  const log = [];
  const poll = () => ({ now: () => log.push("asked"), stop: () => log.push("stopped") });
  return { log, ...createPage({ poll, navigate: (address) => log.push(address), params: [3] }) };
}

test("something slow that ends after the page was left does not move the user", () => {
  const { page, leave, log } = setup();
  page.go("#/a");
  leave();
  page.go("#/b");
  assert.deepEqual(log, ["#/a"]);
});

test("leaving a page ends its requests, polls and the rest", () => {
  const { page, leave, refresh, log } = setup();
  page.poll();
  page.onLeave(() => log.push("cleaned"));
  refresh();
  leave();
  assert.deepEqual(log, ["asked", "stopped", "cleaned"]);
  assert.equal(page.signal.aborted, true);
});
