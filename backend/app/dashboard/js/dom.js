// Build elements. Text always becomes a text node, so text from the server can never become HTML.

const PROPERTIES = new Set(["value", "checked", "disabled", "selected", "hidden", "open", "muted"]);

export function h(tag, props = {}, ...children) {
  const element = document.createElement(tag);
  for (const [name, value] of Object.entries(props ?? {})) {
    if (value === undefined || value === null || value === false) continue;
    if (name.startsWith("on")) {
      if (typeof value !== "function") throw new TypeError(`${name} must be a function`);
      element.addEventListener(name.slice(2).toLowerCase(), value);
    } else if (name === "class") element.className = value;
    else if (PROPERTIES.has(name)) element[name] = value;
    else element.setAttribute(name, value === true ? "" : String(value));
  }
  append(element, children);
  return element;
}

function append(element, children) {
  for (const child of children.flat(Infinity)) {
    if (child === undefined || child === null || child === false) continue;
    element.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
}

// Replace the content. The control with the same data-key keeps the keyboard focus, and what was opened
// stays open.
export function replace(container, ...children) {
  const active = container.contains(document.activeElement) ? document.activeElement : null;
  const key = active?.dataset.key;
  const opened = new Set([...container.querySelectorAll("details[open][data-key]")].map((d) => d.dataset.key));
  const fragment = document.createDocumentFragment();
  append(fragment, children);
  container.replaceChildren(fragment);
  for (const details of container.querySelectorAll("details[data-key]")) {
    if (opened.has(details.dataset.key)) details.open = true;
  }
  if (key) focusKey(key, container);
}

export function focusKey(key, container = document) {
  const wanted = container.querySelector(`[data-key="${CSS.escape(key)}"]`);
  if (wanted && !wanted.disabled) {
    wanted.focus({ preventScroll: true });
    return;
  }
  // The control is gone or not allowed now: stay in the same row, else at the top of the page.
  const row = key.split(":").slice(0, 2).join(":");
  const near = container.querySelector(
    `[data-key^="${CSS.escape(row)}:"]:not(:disabled), [data-key="${CSS.escape(row)}"]`,
  );
  (near ?? [...document.querySelectorAll("h1")].find((title) => title.offsetParent))?.focus({ preventScroll: true });
}

// Leaves the text alone when it is the same, so that it stays selected.
export function setText(element, text) {
  if (element.textContent !== text) element.textContent = text;
}

// Rebuild only when the data has changed, so that a refresh does not disturb the reader.
export function memo(container) {
  let last;
  return (data, build) => {
    const signature = JSON.stringify(data);
    if (signature === last) return;
    last = signature;
    replace(container, build());
  };
}
