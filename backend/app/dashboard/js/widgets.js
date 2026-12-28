import { h, focusKey } from "./dom.js";
import { describe } from "./errors.js";
import { mark } from "./icons.js";

export const statusLabel = ({ tone, label }) => h("span", { class: `status ${tone}` }, mark(tone, 15), h("span", {}, label));

// A button that cannot be used now stays where the keyboard focus is, it only does nothing.
export const button = (label, onClick, { kind = "", disabled = false, ...props } = {}) =>
  h(
    "button",
    {
      type: "button",
      class: `button ${kind}`,
      "aria-disabled": disabled ? "true" : null, // see setDisabled
      onClick: (event) => event.currentTarget.getAttribute("aria-disabled") !== "true" && onClick(event),
      ...props,
    },
    label,
  );

// Copies the text of an element. Browsers allow it only for localhost and https, else it is selected.
export function copyButton(label, element, said) {
  const copy = button(label, async () => {
    try {
      await navigator.clipboard.writeText(element.textContent);
      announce(said);
      copy.textContent = "Copied";
    } catch {
      // Hidden text cannot be selected.
      element.hidden = false;
      element.closest("details")?.setAttribute("open", "");
      getSelection().selectAllChildren(element);
      copy.textContent = "Selected, press Ctrl+C";
    }
    setTimeout(() => {
      copy.textContent = label;
    }, 2500);
  });
  return copy;
}

export function setDisabled(control, disabled) {
  if (disabled) control.setAttribute("aria-disabled", "true");
  else control.removeAttribute("aria-disabled");
}

// Buttons of which one is pressed. `choices` are [value, label], `choose` gets the value.
export const segments = (label, choices, chosen, choose, prefix) =>
  h(
    "div",
    { class: "seg", role: "group", "aria-label": label },
    choices.map(([value, text]) =>
      h("button", { type: "button", "aria-pressed": String(value === chosen), "data-key": prefix && `${prefix}:${value ?? ""}`, onClick: () => choose(value) }, text),
    ),
  );

// The top of a page: its title, a line below it, and what can be done.
export const bar = (title, line, ...actions) => h("div", { class: "bar" }, h("div", { class: "bar-title" }, title, line), h("div", { class: "actions" }, actions));

// The original words of a failure, one click away, so that it can be reported. `key` as below.
export const original = (details, key) =>
  details &&
  h("details", { class: "original", "data-key": key }, h("summary", { "data-key": `${key}:open` }, "Details"), h("p", { class: "code" }, details));

// What a model looks for, with all names one click away. `key` keeps it open when the list is redrawn.
export const objectNames = ({ text, all }, key, before = "") =>
  all
    ? h(
        "details",
        { class: "names", "data-key": key },
        h("summary", { "data-key": `${key}:names` }, before, text),
        h("p", {}, all.join(", ")),
      )
    : h("p", { class: "quiet" }, before, text);

export const empty = (title, text, action = null) =>
  h("div", { class: "empty" }, mark("idle", 56), h("p", { class: "empty-title" }, title), h("p", {}, text), action);

export const nextNote = ({ text, href }) => h("p", { class: "note next" }, h("a", { href, "data-key": "next" }, `Next: ${text}`));

export const loading = (text) => h("p", { class: "loading" }, text);

// An API error in words, with links to what is in the way.
export function errorNote(error, { retry = null, key = "error" } = {}) {
  const { message, details, links } = describe(error);
  return h(
    "div",
    { class: "note bad" },
    h("p", {}, message),
    links.length > 0 &&
      h("p", {}, "Open ", links.map((p, i) => [i > 0 && ", ", h("a", { href: p.href }, p.name)])),
    original(details, key),
    retry && button("Try again", retry, { "data-key": "retry" }),
  );
}

const region = () => document.getElementById("announce");

// For screen readers: the result of something the user did. Never for live data.
export function announce(text) {
  region().textContent = "";
  setTimeout(() => {
    region().textContent = text;
  }, 50);
}

let nextId = 1;

const open = new Map(); // dialog -> closes it, whatever it is doing

// For a change of page.
export const closeDialogs = () => [...open.values()].forEach((close) => close());

function show(dialog, returnTo, isBusy) {
  document.body.append(dialog);
  let leaving = false;
  open.set(dialog, () => {
    leaving = true;
    dialog.close();
  });
  dialog.addEventListener("close", () => {
    if (dialog.open) return; // came late, it is shown again already
    // Browsers let a second Escape through. The answer is still to come, so stay.
    if (isBusy() && !leaving) {
      dialog.showModal();
      return;
    }
    open.delete(dialog);
    dialog.remove();
    // The list may have been rebuilt meanwhile, then the browser cannot return the focus itself.
    if (returnTo && !returnTo.isConnected && returnTo.dataset.key) focusKey(returnTo.dataset.key);
  });
  dialog.showModal();
}

// A form that sends itself. `content` holds elements made by `field`, `submit` gets no arguments and may
// throw an ApiError, which is shown at the field it belongs to. `check` returns { field: message }.
// `layout({ send, problem })` places the button and the problem somewhere else than at the end.
export function form({ head = null, content, submitLabel, busyLabel, submit, check = () => ({}), done = () => {}, danger = false, cancel = null, onBusy = () => {}, layout = null }) {
  const problem = h("div", { class: "problem", role: "alert" });
  const send = h("button", { type: "submit", class: `button ${danger ? "danger" : "primary"}` }, submitLabel);
  const element = h("form", { novalidate: true, onSubmit }, head, layout ? layout({ send, problem }) : [content, problem, h("div", { class: "dialog-actions" }, cancel, send)]);
  let busy = false;
  const setBusy = (now) => {
    busy = now;
    onBusy(now);
    send.disabled = now;
    if (cancel) cancel.disabled = now;
    send.textContent = now ? busyLabel : submitLabel;
  };

  async function onSubmit(event) {
    event.preventDefault();
    if (busy) return;
    clearFieldErrors(...element.querySelectorAll("[data-field]"));
    problem.replaceChildren();
    if (!checkInputs(element, check())) return;
    setBusy(true);
    try {
      await submit();
    } catch (error) {
      setBusy(false);
      if (!showFieldErrors(element, describe(error).fields)) problem.append(errorNote(error));
      return;
    }
    setBusy(false);
    done();
  }

  element.addEventListener("input", (event) => clearFieldErrors(event.target.closest("[data-field]")));
  return element;
}

// The same in a dialog, which closes when it is done.
export function formDialog({ title, intro = null, danger = false, done = () => {}, ...rest }) {
  const id = `dialog-${nextId++}`;
  const returnTo = document.activeElement;
  const cancel = button("Cancel", () => dialog.close());
  let busy = false;
  const inside = form({
    ...rest,
    danger,
    cancel,
    head: [h("h2", { id }, title), intro && h("p", { class: "intro", id: `${id}-intro` }, intro)],
    onBusy: (now) => {
      busy = now;
    },
    done() {
      dialog.close();
      done();
    },
  });
  const dialog = h("dialog", { "aria-labelledby": id, "aria-describedby": intro ? `${id}-intro` : null }, inside);
  dialog.addEventListener("cancel", (event) => busy && event.preventDefault());
  dialog.addEventListener("keydown", (event) => busy && event.key === "Escape" && event.preventDefault());
  dialog.addEventListener("click", (event) => {
    if (event.target.closest?.("a")) dialog.close(); // a link to a pipeline that is in the way
  });
  show(dialog, returnTo, () => busy);
  if (danger) cancel.focus();
  else inside.querySelector("input, select")?.focus();
  return dialog;
}

// Something to read once.
export function noteDialog({ title, content }) {
  const id = `dialog-${nextId++}`;
  const returnTo = document.activeElement;
  const dialog = h("dialog", { "aria-labelledby": id }, h("h2", { id }, title), content, h("div", { class: "dialog-actions" }, button("Done", () => dialog.close(), { kind: "primary" })));
  show(dialog, returnTo, () => false);
  return dialog;
}

export const confirmDialog = ({ title, text, label, busyLabel, action }) =>
  formDialog({ title, intro: text, content: null, submitLabel: label, busyLabel, submit: action, danger: true });

// A labelled control with a hint and a place for its error.
export function field(name, label, control, hint = null) {
  const id = `field-${nextId++}`;
  const hintId = hint ? `${id}-hint` : "";
  control.id = id;
  control.name = name;
  if (hint) control.setAttribute("aria-describedby", hintId);
  return h(
    "div",
    { class: "field", "data-field": name, "data-hint": hintId },
    h("label", { for: id }, label),
    control,
    hint && h("p", { class: "hint", id: hintId }, hint),
    h("p", { class: "field-error", id: `${id}-error` }),
  );
}

export function checkbox(name, label, checked, hint = null) {
  const id = `field-${nextId++}`;
  const control = h("input", { type: "checkbox", id, name, checked, "aria-describedby": hint && `${id}-hint` });
  const element = h(
    "div",
    { class: "field check", "data-field": name },
    h("label", { for: id }, control, h("span", {}, label)),
    hint && h("p", { class: "hint", id: `${id}-hint` }, hint),
    h("p", { class: "field-error" }),
  );
  return { element, control };
}

function setFieldError(box, message) {
  const target = box.querySelector(".field-error");
  target.textContent = message;
  const control = box.querySelector("input, select");
  if (!control) return;
  target.id ||= `error-${nextId++}`;
  control.setAttribute("aria-invalid", "true");
  control.setAttribute("aria-describedby", `${box.dataset.hint ?? ""} ${target.id}`.trim());
}

export function clearFieldErrors(...boxes) {
  for (const box of boxes) {
    if (!box) continue;
    box.querySelector(".field-error").textContent = "";
    box.querySelector("[aria-invalid]")?.removeAttribute("aria-invalid");
  }
}

// False when an error has no field in this form, so that it is shown below the form instead.
function showFieldErrors(form, fields) {
  let first = null;
  let allShown = Object.keys(fields).length > 0;
  for (const [name, message] of Object.entries(fields)) {
    const box = form.querySelector(`[data-field="${CSS.escape(name)}"]`);
    if (!box) {
      allShown = false;
      continue;
    }
    setFieldError(box, message);
    box.closest("details")?.setAttribute("open", "");
    first ??= box;
  }
  // Not every field is an input: another element can say that it gets the focus.
  (first?.querySelector("[data-first]") ?? first?.querySelector("input, select"))?.focus();
  return allShown;
}

function checkInputs(form, others) {
  const wrong = {};
  for (const control of form.elements) {
    const box = control.closest("[data-field]");
    // A list that could not be loaded is disabled, and browsers do not check it then.
    const missing = control.required && control.value.trim() === "";
    if (!box || (!missing && control.checkValidity())) continue;
    const label = control.getAttribute("aria-label") ?? box.querySelector("label").textContent;
    const { validity } = control;
    wrong[box.dataset.field] ??= missing
      ? `${label} is needed.`
      : validity.rangeUnderflow || validity.rangeOverflow || validity.badInput || validity.stepMismatch
        ? `Type ${control.step === "2" ? "an even" : "a"} number from ${control.min} to ${control.max}.`
        : control.title || `${label} is not valid.`;
  }
  Object.assign(wrong, others);
  if (Object.keys(wrong).length === 0) return true;
  showFieldErrors(form, wrong);
  return false;
}

export const numberOrNull = (control) => (control.value.trim() === "" ? null : Number(control.value));
