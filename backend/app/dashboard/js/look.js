// Dark, light, or as the computer or phone is set. Kept in this browser.

export const LOOKS = [
  ["dark", "Dark"],
  ["light", "Light"],
  ["auto", "Like my device"],
];
const KEY = "corevision-look";
const GROUND = { dark: "#0b0d0c", light: "#fbfcfa" };
const system = matchMedia("(prefers-color-scheme: light)");
const listeners = new Set();
let chosen = read();

function read() {
  try {
    const kept = localStorage.getItem(KEY);
    return LOOKS.some(([name]) => name === kept) ? kept : "dark";
  } catch {
    return "dark"; // the browser keeps nothing for this page
  }
}

export const chosenLook = () => chosen;
export const isLight = () => chosen === "light" || (chosen === "auto" && system.matches);

export function applyLook() {
  const now = isLight() ? "light" : "dark";
  document.documentElement.dataset.look = now;
  document.querySelector('meta[name="theme-color"]')?.setAttribute("content", GROUND[now]);
  for (const listener of listeners) listener();
}

export function chooseLook(name) {
  chosen = name;
  try {
    localStorage.setItem(KEY, name);
  } catch {
    // Then it holds until the page is closed.
  }
  applyLook();
}

export const switchLook = () => chooseLook(isLight() ? "dark" : "light");

export function onLook(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

system.addEventListener("change", applyLook);
