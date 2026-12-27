// What the scripts of extensions may use. Everything else of the dashboard can change at any time.
import { h } from "./dom.js";
export { request } from "./api.js";
export { h, memo, replace, setText } from "./dom.js";
export { ApiError, describe, fieldMessage } from "./errors.js";
export { aspectOf, cameraNow, inBackground, isBeginning, isSilent } from "./feed.js";
export { capital, clock, count, moment, percent } from "./format.js";
export { createPicture } from "./picture.js";
export { pipelineControls } from "./pipeline-actions.js";
export { inside, previewView, tiles } from "./preview.js";
export { sortPipelines } from "./status.js";
export { camerasOf, isCurrent, pipelineById, put, refresh, store, subscribe } from "./store.js";
export { announce, button, checkbox, clearFieldErrors, copyButton, empty, errorNote, field, form, formDialog, loading, setDisabled, statusLabel } from "./widgets.js";

// `address` of a CSS file, for example new URL("notes.css", import.meta.url).
export const addStyle = (address) => document.head.append(h("link", { rel: "stylesheet", href: String(address) }));
