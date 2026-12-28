import { api } from "../api.js";
import { h, memo, setText } from "../dom.js";
import { cameraNow, inBackground, isSilent, keyOf } from "../feed.js";
import { count, moment } from "../format.js";
import { icon } from "../icons.js";
import { copyOf, createPictures, forget, lastPicture } from "../pictures.js";
import { describe } from "../errors.js";
import { nextStep } from "../first-steps.js";
import { cameraHelp, cameraStatus } from "../status.js";
import { drop, dropOver, isCurrent, put, readModels, refresh, store, subscribe } from "../store.js";
import { announce, bar, button, checkbox, confirmDialog, empty, errorNote, field, formDialog, loading, nextNote, statusLabel } from "../widgets.js";

export default function cameras(root, page) {
  const busy = new Map(); // camera id -> what is being done
  const errors = new Map(); // camera id -> what went wrong last
  const search = h("input", { type: "search", id: "camera-search", placeholder: "Name or tag", autocomplete: "off", onInput: draw });
  const tools = h("div", { class: "tools", hidden: true }, h("label", { class: "visually-hidden", for: "camera-search" }, "Search name or tag"), search);
  const body = h("div", {}, loading("Loading cameras"));
  const next = h("div", {});
  const summary = h("p", { class: "quiet" });
  const rebuild = memo(body);
  const rebuildNext = memo(next);

  const pictures = createPictures(root, () => draw());
  root.append(
    bar(h("h1", { tabindex: "-1" }, "Cameras"), summary, tools, pictures.play, button([icon("plus", 16, 2.2), "Add camera"], () => edit(null), { kind: "primary", "data-key": "add" })),
    h("div", { class: "simple above" }, next),
    body,
  );
  let live = []; // { pipeline, index, canvas }
  let wanted = page.params[0] ?? null; // the camera whose form the address asks for

  function draw() {
    const list = store.cameras;
    if (!list) {
      tools.hidden = true;
      if (store.error) rebuild(["error", store.error.message], () => errorNote(store.error, { retry: refresh }));
      return;
    }
    tools.hidden = list.length < 2;
    if (list.length > 0 && store.pipelines.length === 0 && !store.models) readModels();
    const step = nextStep(store);
    rebuildNext(step, () => step && nextNote(step));
    dropOver(errors);
    const text = search.value.trim().toLowerCase();
    const shown = list.filter((c) => `${c.name} ${c.tags ?? ""}`.toLowerCase().includes(text)).map(cameraNow);
    const out = list.map(cameraNow).filter((c) => c.enabled && c.status === "offline").length;
    setText(summary, list.length === 0 ? "" : !isCurrent() ? "CoreVision cannot read the state now." : out > 0 ? `${out} of ${count(list.length, "camera")} without a signal` : count(list.length, "camera"));
    const running = store.pipelines.filter((p) => p.state === "RUNNING" && isCurrent());
    pictures.follow(running);
    const sources = new Map(); // camera id -> the running scenario that shows it
    for (const p of running) {
      if (pictures.state(p.id) !== "live") continue;
      p.camera_ids.forEach((id, index) => usable(p, id) && !sources.has(id) && sources.set(id, { pipeline: p, index }));
    }
    if (wanted !== null) {
      const camera = list.find((c) => c.id === wanted);
      wanted = null;
      if (camera) edit(camera);
    }
    rebuild([[...sources].map(([id, s]) => [id, s.pipeline.id, s.index]), shown.map((c) => Boolean(lastPicture(c.id))), store.pipelines.map((p) => [p.id, p.name, p.camera_ids]), shown, shown.map((c) => cameraStatus(c).label), [...busy], [...errors].map(([id, e]) => [id, e.message]), list.length, isCurrent()], () => {
      live = [];
      if (list.length === 0) {
        return empty("No cameras yet", "Add the video address of your camera. It starts with rtsp://. The camera's manual or app shows it.");
      }
      if (shown.length === 0) return empty("No camera matches", "Try another name or tag.");
      return h("ul", { class: "camera-grid" }, shown.map((camera) => card(camera, sources.get(camera.id))));
    });
  }

  const usable = (pipeline, id) => {
    const camera = store.cameras.find((c) => c.id === id);
    return camera !== undefined && cameraNow(camera).status === "online" && !isSilent(pipeline.id, id);
  };

  function pictureOf(camera, source) {
    if (source) {
      const canvas = h("canvas", { "aria-hidden": "true" });
      live.push({ ...source, canvas });
      return canvas;
    }
    const kept = lastPicture(camera.id);
    if (kept) return [copyOf(kept, { class: "old" }), h("span", { class: "picture-note" }, "Last picture")];
    return h("div", { class: "no-picture" }, icon("camera", 34, 1.3), h("span", {}, "The picture comes when a scenario uses this camera"));
  }

  function card(camera, source) {
    const status = cameraStatus(camera, isCurrent());
    const help = isCurrent() && camera.enabled && camera.status === "offline" ? cameraHelp(camera.status_reason) : null;
    const doing = busy.get(camera.id);
    const users = store.pipelines.filter((p) => p.camera_ids.includes(camera.id));
    const act = (name, label, onClick, props = {}) =>
      button(label, onClick, { "data-key": `c:${camera.id}:${name}`, "aria-label": `${label} ${camera.name}`, disabled: Boolean(doing), ...props });
    return h(
      "li",
      { class: "row camera" },
      h("div", { class: "camera-picture onpic" }, pictureOf(camera, source)),
      h(
        "div",
        { class: "row-main" },
        h("h2", {}, camera.name),
        h("p", { class: "address" }, camera.rtsp_url),
        camera.tags && h("p", { class: "quiet" }, `Tags: ${camera.tags}`),
        help && h("p", { class: "reason" }, `${help.wrong} ${help.check}`),
        users.length > 0 && h("p", { class: "quiet" }, "Used by ", users.map((p, i) => [i > 0 && ", ", h("a", { href: `#/live/${p.id}`, "data-key": `c:${camera.id}:p${p.id}` }, p.name)])),
        !camera.watched && h("p", { class: "quiet" }, `Last check: ${moment(camera.checked_at)}`),
      ),
      statusLabel(doing ? { tone: "busy", label: doing } : status),
      h(
        "div",
        { class: "actions" },
        act("check", "Check again", () => run(camera, "Checking", () => api.checkCamera(camera.id), (c) => `${c.name}: ${cameraStatus(c).label}`)),
        act("toggle", camera.enabled ? "Switch off" : "Switch on", () =>
          run(camera, camera.enabled ? "Switching off" : "Switching on", () => api.updateCamera(camera.id, { enabled: !camera.enabled }), (c) => `${c.name} is ${c.enabled ? "switched on" : "switched off"}`),
        ),
        act("edit", "Edit", () => edit(camera)),
        act("delete", "Delete", () => remove(camera)),
      ),
      errors.has(camera.id) && errorNote(errors.get(camera.id), { key: `c:${camera.id}:error` }),
    );
  }

  async function run(camera, doing, action, done) {
    errors.delete(camera.id);
    busy.set(camera.id, doing);
    draw();
    try {
      const saved = await action();
      put("cameras", saved);
      announce(done(saved));
    } catch (error) {
      errors.set(camera.id, error);
      announce(describe(error).message);
    }
    busy.delete(camera.id);
    draw();
  }

  function remove(camera) {
    confirmDialog({
      title: `Delete ${camera.name}?`,
      text: "Its address and password are removed. Scenarios that use it cannot start until you choose another camera.",
      label: "Delete camera",
      busyLabel: "Deleting",
      async action() {
        await api.deleteCamera(camera.id);
        errors.delete(camera.id);
        forget(camera.id);
        drop("cameras", camera.id);
        refresh();
        announce(`${camera.name} is deleted`);
      },
    });
  }

  page.onLeave(subscribe(draw));
  const painter = setInterval(() => {
    if (document.hidden) return;
    for (const { pipeline, index, canvas } of live) pictures.draw(pipeline, index, canvas);
  }, 100);
  const ticker = setInterval(() => {
    if (document.hidden) {
      if (inBackground()) pictures.follow([]);
      return;
    }
    draw();
    pictures.keep((store.pipelines ?? []).filter((p) => p.state === "RUNNING"), (p, c) => usable(p, c.id), (p, c, track) => keyOf(p.id, c, track));
  }, 1000);
  page.onLeave(() => {
    clearInterval(painter);
    clearInterval(ticker);
    pictures.stop();
  });

  function edit(camera) {
    const name = h("input", { type: "text", required: true, maxlength: 100, autocomplete: "off", value: camera?.name ?? "" });
    const address = h("input", {
      type: "text",
      class: "code",
      inputmode: "url",
      required: true,
      maxlength: 2048,
      autocomplete: "off",
      autocapitalize: "none",
      spellcheck: "false",
      placeholder: "rtsp://user:password@192.168.1.20:554/stream",
      value: camera?.rtsp_url ?? "",
    });
    const tags = h("input", { type: "text", maxlength: 255, autocomplete: "off", value: camera?.tags ?? "" });
    const enabled = checkbox("enabled", "Switched on", camera?.enabled ?? true, "A scenario cannot start with a camera that is switched off.");
    const masked = camera?.rtsp_url.includes("***");
    formDialog({
      title: camera ? `Edit ${camera.name}` : "Add camera",
      content: [
        field("name", "Name", name),
        field(
          "rtsp_url",
          "Address",
          address,
          masked
            ? "The password is hidden. Leave *** as it is to keep it, or type a new one in its place."
            : "Starts with rtsp://. The camera's manual or app shows it. Add user name and password if the camera needs them.",
        ),
        field("tags", "Tags", tags, "Optional, separated by commas."),
        enabled.element,
      ],
      submitLabel: camera ? "Save" : "Add camera",
      busyLabel: camera ? "Saving" : "Checking the camera",
      async submit() {
        const values = {
          name: name.value.trim(),
          rtsp_url: address.value.trim(),
          tags: tags.value.trim() || null,
          enabled: enabled.control.checked,
        };
        let saved;
        if (camera) {
          const changes = Object.fromEntries(Object.entries(values).filter(([key, value]) => value !== camera[key]));
          saved = Object.keys(changes).length > 0 ? await api.updateCamera(camera.id, changes) : camera;
        } else saved = await api.createCamera(values);
        errors.delete(saved.id);
        put("cameras", saved);
        draw();
        announce(`${saved.name} is saved. ${cameraStatus(saved).label}`);
      },
    });
  }
}
