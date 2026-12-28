import { h, replace } from "./dom.js";
import { icon, mark } from "./icons.js";

// Ctrl K: go to a page or do something, without a mouse. `entries()` gives groups of
// { title, items: [{ name, icon or tone, words, run }] }.
export function createCommand(entries) {
  const input = h("input", { type: "text", role: "combobox", "aria-expanded": "true", "aria-controls": "command-list", "aria-label": "Search and do", autocomplete: "off", spellcheck: "false", placeholder: "Go to a scenario, or type what you want to do", onInput: draw });
  const list = h("div", { id: "command-list", role: "listbox", "aria-label": "Results" });
  const key = (name) => h("kbd", {}, name);
  const dialog = h(
    "dialog",
    { class: "command", "aria-label": "Search and do" },
    input,
    list,
    h("div", { class: "command-keys", "aria-hidden": "true" }, h("span", {}, key("↑"), " ", key("↓"), " choose"), h("span", {}, key("Enter"), " open"), h("span", {}, key("Esc"), " close")),
  );
  let shown = [];
  let at = 0;

  function choose(next) {
    at = next;
    shown.forEach(({ element }, i) => element.setAttribute("aria-selected", String(i === at)));
    const active = shown[at]?.element;
    if (active) {
      input.setAttribute("aria-activedescendant", active.id);
      active.scrollIntoView({ block: "nearest" });
    } else input.removeAttribute("aria-activedescendant");
  }

  function run(item) {
    dialog.close();
    item.run();
  }

  function draw() {
    const wanted = input.value.trim().toLowerCase().split(/\s+/);
    shown = [];
    const groups = entries()
      .map(({ title, items }) => ({ title, items: items.filter(({ name, words = "" }) => wanted.every((w) => `${name} ${words}`.toLowerCase().includes(w))) }))
      .filter(({ items }) => items.length > 0);
    replace(
      list,
      groups.map(({ title, items }) =>
        h(
          "div",
          { role: "group", "aria-label": title },
          h("p", { class: "command-title", "aria-hidden": "true" }, title),
          items.map((item) => {
            const element = h("div", { role: "option", id: `command-${shown.length}`, class: "command-item", onClick: () => run(item) }, item.tone ? mark(item.tone, 17) : icon(item.icon), h("span", {}, item.name), item.hint && h("span", { class: "quiet" }, item.hint));
            shown.push({ element, item });
            return element;
          }),
        ),
      ),
      groups.length === 0 && h("p", { class: "command-title" }, "Nothing has this name."),
    );
    choose(0);
  }

  input.addEventListener("keydown", (event) => {
    if ((event.key === "ArrowDown" || event.key === "ArrowUp") && shown.length > 0) {
      event.preventDefault();
      choose((at + (event.key === "ArrowDown" ? 1 : shown.length - 1)) % shown.length);
    } else if (event.key === "Enter" && !event.isComposing && shown[at]) {
      event.preventDefault();
      run(shown[at].item);
    }
  });
  dialog.addEventListener("click", (event) => event.target === dialog && dialog.close());
  dialog.addEventListener("close", () => dialog.remove());

  function open() {
    if (dialog.open || document.querySelector("dialog[open]")) return;
    document.body.append(dialog);
    input.value = "";
    draw();
    dialog.showModal();
    input.focus();
  }

  document.addEventListener("keydown", (event) => {
    if (!(event.ctrlKey || event.metaKey) || event.altKey || event.key.toLowerCase() !== "k") return;
    event.preventDefault();
    if (dialog.open) dialog.close();
    else open();
  });
  return { open, close: () => dialog.close() };
}
