// What the scripts of extensions may use. Everything else of the dashboard can change at any time.
import { h } from "./dom.js";
export { request } from "./api.js";
export { h, memo, replace, setText } from "./dom.js";
export { ApiError } from "./errors.js";
export { cameraNow } from "./feed.js";
export { capital, clock, percent } from "./format.js";
export { inside, tiles } from "./preview.js";
export { camerasOf, isCurrent, pipelineById, store, subscribe } from "./store.js";
export { announce, button, empty, errorNote, loading, setDisabled, statusLabel } from "./widgets.js";

// `address` of a CSS file, for example new URL("notes.css", import.meta.url).
export const addStyle = (address) => document.head.append(h("link", { rel: "stylesheet", href: String(address) }));
