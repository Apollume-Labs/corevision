// What needs real elements. Only run.html runs this.
import assert from "node:assert/strict";
import { test } from "node:test";

import { h, memo, setText } from "../../app/dashboard/js/dom.js";
import { ApiError } from "../../app/dashboard/js/errors.js";
import { button, checkbox, closeDialogs, copyButton, field, form as makeForm, formDialog, objectNames } from "../../app/dashboard/js/widgets.js";

// Browsers send this event late to a page in the background.
const closed = (dialog) => dialog.dispatchEvent(new Event("close"));
const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
async function until(condition) {
  for (let i = 0; i < 300 && !condition(); i += 1) await pause(10);
  assert.ok(condition(), String(condition));
}
const place = (...children) => {
  const box = h("div", {}, children);
  document.body.append(box);
  return box;
};

test("text from outside stays text", () => {
  const element = h("p", { title: '"><b>' }, "<img src=x onerror=alert(1)>");
  assert.equal(element.children.length, 0);
  assert.equal(element.textContent, "<img src=x onerror=alert(1)>");
});

test("the same text is not written again, so it stays selected", () => {
  const box = place("rtsp://a");
  getSelection().selectAllChildren(box);
  setText(box, "rtsp://a");
  assert.equal(String(getSelection()), "rtsp://a");
  box.remove();
});

test("a button keeps the focus while it is busy, and does nothing", () => {
  const box = place();
  const draw = memo(box);
  let clicks = 0;
  const show = (disabled) => draw(disabled, () => button("Check", () => (clicks += 1), { disabled, "data-key": "c:1:check" }));
  show(false);
  box.firstChild.focus();
  box.firstChild.click();
  show(true);
  assert.equal(document.activeElement, box.firstChild);
  box.firstChild.click();
  show(false);
  assert.equal(document.activeElement, box.firstChild);
  assert.equal(clicks, 1);
  box.remove();
});

test("a list that was opened stays open when it is redrawn", () => {
  const box = place();
  const draw = memo(box);
  const show = (text) => draw(text, () => objectNames({ text, all: ["a", "b"] }, "m:1"));
  show("one");
  box.querySelector("details").open = true;
  show("two");
  assert.equal(box.querySelector("details").open, true);
  assert.equal(box.querySelector("summary").textContent, "two");
  box.remove();
});

function form(submit, more = {}) {
  const input = h("input", { type: "text" });
  const content = h("div", { "data-field": "name" }, h("label", {}, "Name"), input, h("p", { class: "field-error" }));
  const dialog = formDialog({ title: "Test", content, submitLabel: "Save", busyLabel: "Saving", submit, ...more });
  return { dialog, input, send: () => dialog.querySelector("form").requestSubmit() };
}

test("a form that is sending cannot be closed, and shows its error", async () => {
  let fail;
  const { dialog, send } = form(() => new Promise((_, reject) => (fail = reject)));
  send();
  assert.equal(dialog.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", cancelable: true })), false);
  assert.equal(dialog.dispatchEvent(new Event("cancel", { cancelable: true })), false);
  dialog.close(); // as browsers do on a second Escape
  closed(dialog);
  assert.equal(dialog.open, true);
  fail(new ApiError(409, "x", "It did not work."));
  await until(() => dialog.textContent.includes("It did not work."));
  assert.equal(dialog.open && dialog.isConnected, true);
  dialog.close();
  closed(dialog);
  assert.equal(dialog.isConnected, false);
});

test("a form is sent once, also after a double click", async () => {
  let sent = 0;
  let done;
  const { dialog, send } = form(() => new Promise((resolve) => (sent += 1, done = resolve)));
  send();
  dialog.querySelector("form").dispatchEvent(new Event("submit", { cancelable: true })); // the button is disabled already
  assert.equal(sent, 1);
  done();
  await until(() => !dialog.open);
  closed(dialog);
});

test("after a dialog the focus is back at its button, also when that was drawn again", () => {
  const box = place();
  const draw = memo(box);
  const show = (n) => draw(n, () => [button("Other", () => {}, { "data-key": "c:1:other" }), button("Edit", () => {}, { "data-key": "c:1:edit" })]);
  show(1);
  box.lastChild.focus();
  const { dialog } = form(async () => {});
  show(2);
  dialog.close();
  closed(dialog);
  assert.equal(document.activeElement, box.lastChild);
  box.remove();
});

test("when the focused control is gone, the focus stays in its row", () => {
  const box = place();
  const draw = memo(box);
  const show = (names) => draw(names, () => names.map((name) => button(name, () => {}, { "data-key": name })));
  show(["c:1:edit", "c:2:edit", "c:2:delete"]);
  box.lastChild.focus();
  show(["c:1:edit", "c:2:edit"]);
  assert.equal(document.activeElement, box.lastChild);
  box.remove();
});

test("a number out of range is asked for in plain words", () => {
  const input = h("input", { type: "number", min: 0, max: 100, value: "101" });
  const { dialog, send } = form(async () => {}, { content: field("threshold", "How sure, at least", input) });
  send();
  assert.equal(dialog.querySelector(".field-error").textContent, "Type a number from 0 to 100.");
  dialog.close();
  closed(dialog);
});

test("a change of page closes a form that is sending", async () => {
  const { dialog, send } = form(() => new Promise(() => {}));
  send();
  closeDialogs();
  closed(dialog);
  assert.equal(dialog.isConnected, false);
});

test("an own check is shown at its field and connected to it", async () => {
  let sent = false;
  const { dialog, input, send } = form(async () => (sent = true), { check: () => ({ name: "Choose one." }) });
  send();
  const error = dialog.querySelector(".field-error");
  assert.equal(error.textContent, "Choose one.");
  assert.equal(input.getAttribute("aria-describedby"), error.id);
  assert.equal(document.activeElement, input);
  assert.equal(sent, false);
  dialog.close();
  closed(dialog);
  assert.equal(dialog.isConnected, false);
});

test("a text is copied, or selected where the browser does not allow it", async () => {
  const text = h("code", {}, "a text");
  const copy = copyButton("Copy", text, "Copied it");
  const box = place(text, copy);
  const written = [];
  let allowed = true;
  const { clipboard } = navigator;
  const writeText = async (value) => {
    if (!allowed) throw new Error("no");
    written.push(value);
  };
  Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
  getSelection().removeAllRanges();
  copy.click();
  await until(() => copy.textContent === "Copied");
  assert.deepEqual(written, ["a text"]);
  assert.equal(getSelection().toString(), "");
  allowed = false;
  copy.click();
  await until(() => copy.textContent.startsWith("Selected"));
  assert.equal(getSelection().toString(), "a text");
  await until(() => copy.textContent === "Copy");
  Object.defineProperty(navigator, "clipboard", { configurable: true, value: clipboard });
  box.remove();
});

test("a form that is part of a page sends itself once, and shows what is wrong at its fields", async () => {
  const size = h("input", { type: "number", min: 1, max: 5, required: true, "aria-label": "Size" });
  const canvas = h("div", { tabindex: "-1", "data-first": true });
  const group = h("div", { "data-field": "size" }, canvas, size, h("p", { class: "field-error" }));
  const on = checkbox("on", "On", true);
  let answer;
  let sent = 0;
  let done = 0;
  const element = makeForm({
    content: [group, on.element],
    submitLabel: "Save",
    busyLabel: "Saving",
    submit: () => ((sent += 1), new Promise((resolve, reject) => (answer = { resolve, reject }))),
    done: () => (done += 1),
  });
  const box = place(element);
  const save = element.querySelector("[type=submit]");
  const said = () => group.querySelector(".field-error").textContent;
  save.click();
  assert.equal(said(), "Size is needed.");
  assert.equal(document.activeElement, canvas);
  size.value = "3";
  save.click();
  element.requestSubmit();
  assert.equal(sent, 1);
  assert.equal(save.textContent, "Saving");
  answer.reject(new ApiError(422, "validation_error", "x", { fields: [{ field: "size", message: "is odd" }] }));
  await until(() => said() === "size is odd.");
  assert.ok(!save.disabled);
  save.click();
  answer.resolve();
  await until(() => done === 1);
  assert.deepEqual([sent, said()], [2, ""]);
  box.remove();
});
