import { api } from "../api.js";
import { h, memo } from "../dom.js";
import { moment } from "../format.js";
import { cameraStatus } from "../status.js";
import { announce, button, checkbox, confirmDialog, empty, errorNote, field, formDialog, loading, statusLabel } from "../widgets.js";

export default function cameras(root, page) {
  let list = null;
  const busy = new Map(); // camera id -> what is being done
  const errors = new Map(); // camera id -> what went wrong last
  const search = h("input", { type: "search", id: "camera-search", autocomplete: "off", onInput: draw });
  const tools = h("div", { class: "tools", hidden: true }, h("label", { for: "camera-search" }, "Search name or tag"), search);
  const body = h("div", {}, loading("Loading cameras"));
  const rebuild = memo(body);

  root.append(
    h(
      "div",
      { class: "page-head" },
      h("h1", { tabindex: "-1" }, "Cameras"),
      button("Add camera", () => edit(null), { kind: "primary", "data-key": "add" }),
    ),
    tools,
    body,
  );

  const poll = page.poll(async () => {
    try {
      list = await api.cameras(page.signal);
      draw();
    } catch (error) {
      if (page.signal.aborted || (list && error.code === "network")) return;
      list = null;
      tools.hidden = true;
      rebuild(["error", error.message], () => errorNote(error, { retry: () => poll.now() }));
    }
  }, 5000);

  function draw() {
    if (!list) return;
    tools.hidden = list.length < 2;
    const wanted = search.value.trim().toLowerCase();
    const shown = list.filter((c) => `${c.name} ${c.tags ?? ""}`.toLowerCase().includes(wanted));
    rebuild([shown, [...busy], [...errors].map(([id, e]) => [id, e.message]), list.length], () => {
      if (list.length === 0) {
        return empty("No cameras yet", "Add the RTSP address of a camera in your network. Nightglass checks at once whether it answers.");
      }
      if (shown.length === 0) return empty("No camera matches", "Try another name or tag.");
      return h("ul", { class: "rows" }, shown.map(row));
    });
  }

  function row(camera) {
    const status = cameraStatus(camera);
    const doing = busy.get(camera.id);
    const act = (name, label, onClick, props = {}) =>
      button(label, onClick, { "data-key": `c:${camera.id}:${name}`, "aria-label": `${label} ${camera.name}`, disabled: Boolean(doing), ...props });
    return h(
      "li",
      { class: "row" },
      h(
        "div",
        { class: "row-main" },
        h("h2", { class: "row-title" }, camera.name),
        h("p", { class: "address" }, camera.rtsp_url),
        camera.tags && h("p", { class: "quiet" }, `Tags: ${camera.tags}`),
        status.reason && h("p", { class: "reason" }, status.reason),
        h("p", { class: "quiet" }, `Last check: ${moment(camera.checked_at)}`),
      ),
      statusLabel(doing ? { tone: "busy", label: doing } : status),
      h(
        "div",
        { class: "actions" },
        act("check", "Check again", () => run(camera, "Checking", () => api.checkCamera(camera.id), (c) => `${c.name}: ${cameraStatus(c).label}`)),
        act("toggle", camera.enabled ? "Disable" : "Enable", () =>
          run(camera, camera.enabled ? "Disabling" : "Enabling", () => api.updateCamera(camera.id, { enabled: !camera.enabled }), (c) => `${c.name} is ${c.enabled ? "enabled" : "disabled"}`),
        ),
        act("edit", "Edit", () => edit(camera)),
        act("delete", "Delete", () => remove(camera), { kind: "quiet-danger" }),
      ),
      errors.has(camera.id) && errorNote(errors.get(camera.id)),
    );
  }

  async function run(camera, doing, action, done) {
    errors.delete(camera.id);
    busy.set(camera.id, doing);
    draw();
    try {
      const saved = await action();
      put(saved);
      announce(done(saved));
    } catch (error) {
      errors.set(camera.id, error);
      announce(error.message);
    }
    busy.delete(camera.id);
    draw();
  }

  function put(camera) {
    if (!list) return;
    const at = list.findIndex((c) => c.id === camera.id);
    if (at < 0) list.push(camera);
    else list[at] = camera;
  }

  function remove(camera) {
    confirmDialog({
      title: `Delete ${camera.name}?`,
      text: "Its address and password are removed. Pipelines that use it cannot start until you choose another camera.",
      label: "Delete camera",
      busyLabel: "Deleting",
      async action() {
        await api.deleteCamera(camera.id);
        list = list?.filter((c) => c.id !== camera.id) ?? null;
        errors.delete(camera.id);
        draw();
        announce(`${camera.name} is deleted`);
      },
    });
  }

  function edit(camera) {
    const name = h("input", { type: "text", required: true, maxlength: 100, autocomplete: "off", value: camera?.name ?? "" });
    const address = h("input", {
      type: "text",
      class: "mono",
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
    const enabled = checkbox("enabled", "Enabled", camera?.enabled ?? true, "Pipelines cannot start with a disabled camera.");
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
            : "The RTSP address, with user name and password if the camera needs them.",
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
        put(saved);
        draw();
        announce(`${saved.name} is saved. ${cameraStatus(saved).label}`);
      },
    });
  }
}
