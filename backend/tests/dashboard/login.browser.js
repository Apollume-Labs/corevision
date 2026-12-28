// The login page, with a made-up API. Only run.html runs this.
import assert from "node:assert/strict";
import { test } from "node:test";

import { ApiError, networkError } from "../../app/dashboard/js/errors.js";
import { showLogin } from "../../app/dashboard/js/login.js";

const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function open(states, answers = {}) {
  const { title } = document;
  const main = document.createElement("main");
  document.body.append(main);
  const sent = [];
  let entered = 0;
  const act = (name) => async (data) => {
    sent.push([name, data]);
    if (answers[name]?.length) throw answers[name].shift();
  };
  const api = {
    async session() {
      const next = states.length > 1 ? states.shift() : states[0];
      if (next instanceof Error) throw next;
      return { state: next };
    },
    logIn: act("logIn"),
    setUp: act("setUp"),
  };
  await showLogin(main, () => (entered += 1), api, { wait: () => pause(1) });
  return {
    main,
    sent,
    entered: () => entered,
    text: () => main.innerText,
    input: (name) => main.querySelector(`input[name="${name}"]`),
    async send(values) {
      for (const [name, value] of Object.entries(values)) this.input(name).value = value;
      main.querySelector("button[type=submit]").click();
      await pause(5);
    },
    end() {
      main.remove();
      document.title = title;
    },
  };
}

test("who is logged in sees no login page", async () => {
  const page = await open(["logged_in"]);
  assert.equal(page.entered(), 1);
  page.end();
});

test("log in, with a wrong password first", async () => {
  const wrong = new ApiError(401, "wrong_login", "The name or the password is not right.");
  const page = await open(["login_required"], { logIn: [wrong] });
  assert.equal(document.activeElement, page.input("name"));
  assert.equal(page.input("password").autocomplete, "current-password");
  await page.send({ name: "", password: "" });
  assert.ok(page.text().includes("Password is needed."));
  assert.equal(page.sent.length, 0);
  await page.send({ name: " Admin ", password: " a b " });
  assert.ok(page.text().includes("The name or the password is not right."));
  assert.equal(page.entered(), 0);
  await page.send({});
  assert.deepEqual(page.sent[1], ["logIn", { name: "Admin", password: " a b " }]);
  assert.equal(page.entered(), 1);
  page.end();
});

test("the first page makes the account", async () => {
  const wrong = new ApiError(403, "wrong_setup_code", "This is not the newest setup code. Use the last one in the log, or the one that reset_login showed.");
  const page = await open(["setup_required"], { setUp: [wrong] });
  const right = { code: " 12-34 ", name: "Admin", password: "four plain small words", again: "four plain small words" };
  await page.send({ ...right, password: "short", again: "short" });
  assert.ok(page.text().includes("Use at least 15 characters."));
  await page.send({ ...right, again: "four plain small word" });
  assert.ok(page.text().includes("The two passwords are not the same."));
  assert.equal(page.sent.length, 0);
  await page.send(right);
  assert.equal(document.activeElement, page.input("code"));
  await page.send({});
  assert.deepEqual(page.sent[1], ["setUp", { code: "12-34", name: "Admin", password: "four plain small words" }]);
  assert.equal(page.entered(), 1);
  page.end();
});

test("it waits for a backend that is late", async () => {
  const page = await open([networkError(), networkError(), "login_required"]);
  assert.ok(page.input("password"));
  page.end();
});
