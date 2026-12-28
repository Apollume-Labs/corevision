import { api } from "../api.js";
import { h, memo, setText } from "../dom.js";
import { describe } from "../errors.js";
import { cameraNow, feedState, inBackground, isSilent, keyOf, lanes, lastHeard, measured, recent, setMeasured, sightingOf } from "../feed.js";
import { at, next, pick } from "../follow.js";
import { clock, count, duration, percent } from "../format.js";
import { drawLanes, drawSpark } from "../graphs.js";
import { icon, mark, openMark } from "../icons.js";
import { copyOf, cutInto, keepCuts, keepPicture, lastPicture, pictureOfKind, shownEvent } from "../pictures.js";
import { createPicture } from "../picture.js";
import { pipelineControls } from "../pipeline-actions.js";
import { lowestPercent, previewView, tiles, toScore } from "../preview.js";
import { scenarioState, whatIsWrong } from "../scenario.js";
import { cameraStatus, looksFor, modelStatus } from "../status.js";
import { camerasOf, drop, isCurrent, pipelineById, put, readModels, refresh, store, subscribe } from "../store.js";
import { announce, button, copyButton, empty, errorNote, loading, setDisabled, statusLabel } from "../widgets.js";

const LEFT = 4000; // ms: an object that is followed and not seen for this long has gone

// One scenario: its live picture, and what is seen in it.
export default function live(root, page) {
  const [pipelineId] = page.params;
  let cameraId = page.params[1] ?? null;
  let pipeline = null;
  let cameras = [];
  let paused = matchMedia("(prefers-reduced-motion: reduce)").matches; // then nothing moves without a click

  // ---- Page

  const title = h("h1", { tabindex: "-1" }, "Live");
  const video = h("video", { muted: true, autoplay: true, playsinline: true, "aria-hidden": "true", tabindex: "-1" });
  const old = h("div", { class: "old-picture", "aria-hidden": "true" });
  const message = h("div", { class: "screen-message" });
  const frame = h("div", { class: "frame" }, old, video); // has the shape of one camera, also in full screen
  const line = h("div", { class: "live-line" });
  const choice = h("div", { class: "live-cameras" });
  const slider = createSlider();
  const pause = button("Pause", () => {
    paused = !paused;
    if (paused) keepLast();
    update();
  }, { kind: "glass", "data-key": "pause" });
  const full = button(icon("full"), () => screen.requestFullscreen?.().catch(() => announce("Full screen is not possible here")), { kind: "glass square", "aria-label": "Full screen", title: "Full screen" });
  full.hidden = !document.fullscreenEnabled;
  const run = h("span", { class: "live-run" });
  const settings = h("a", { class: "button glass square", href: `#/pipelines/${pipelineId}`, "aria-label": "Settings of this scenario", title: "Settings" }, icon("gear"));
  const screen = h(
    "section",
    { class: "screen onpic", "aria-label": "Live picture" },
    frame,
    message,
    h("div", { class: "live-head" }, h("div", { class: "live-title" }, title, line), h("div", { class: "live-tools" }, choice, slider.element, pause, run, full, settings)),
  );
  const problem = h("div", {});
  const below = h("div", {});
  const panels = h("div", { class: "live-panels" });
  const other = h("div", { class: "simple" }, loading("Loading"));
  const start = h("div", {}, h("div", { class: "bar" }, h("h1", { tabindex: "-1" }, "Live")), other);
  const layout = h("div", { class: "live", hidden: true }, screen, problem, below, panels);
  root.append(start, layout);

  const controls = pipelineControls({
    changed: (p) => put("pipelines", p),
    removed: (p) => {
      drop("pipelines", p.id);
      page.go("#/");
    },
    redraw: update,
    edit: (p) => page.go(`#/pipelines/${p.id}/change`),
  });
  const { picture, follow, select } = createPicture(video, () => {
    if (!pipeline) return;
    drawCameras();
    drawScreen();
  });

  // ---- What extensions add to the large picture

  const layers = new Map();
  const attempt = (part, work) => {
    try {
      work();
    } catch (error) {
      console.error("A part of an extension does not work", error);
      const layer = layers.get(part);
      layer?.over?.remove();
      layer?.below?.remove();
      layer?.action?.remove();
      layers.set(part, null);
    }
  };
  function addLayers() {
    for (const part of page.extensions.liveLayers(layers)) {
      attempt(part, () => {
        const layer = part.liveLayer(page);
        layers.set(part, layer);
        if (layer.over) frame.append(layer.over);
        if (layer.below) below.append(layer.below);
        if (layer.action) pause.before(layer.action);
      });
    }
    drawScreen();
  }
  page.onLeave(page.extensions.subscribe(addLayers));

  // ---- What is shown

  function show(nextCamera) {
    cameraId = nextCamera;
    history.replaceState(null, "", `#/live/${pipelineId}/${nextCamera}`);
    chosenObject.reset();
    update();
  }

  // The start or the picture. What had the keyboard focus may be hidden now, then go to the title.
  function open(part) {
    const before = part === start ? layout : start;
    const hadFocus = before.contains(document.activeElement);
    before.hidden = true;
    part.hidden = false;
    if (hadFocus) part.querySelector("h1").focus();
  }

  const rebuildOther = memo(other);
  function update() {
    if (page.signal.aborted) return; // an answer that came after the page was left
    if (!store.pipelines) {
      if (store.error) {
        open(start);
        rebuildOther(["error", store.error.message], () => errorNote(store.error, { retry: refresh }));
      }
      return;
    }
    pipeline = pipelineById(pipelineId);
    if (!pipeline) {
      follow(null);
      page.title("Live");
      rebuildOther("gone", () => empty("This scenario does not exist.", "It may have been deleted.", h("a", { class: "button", href: "#/" }, "Go to the overview")));
      open(start);
      return;
    }
    cameras = camerasNow();
    if (!cameras.some((c) => c.id === cameraId)) cameraId = cameras[0]?.id ?? null;
    follow(inBackground() || paused ? null : pipeline);
    drawCameras();
    drawScreen();
    slider.update();
    open(layout);
    drawBelow();
  }

  // ---- The large picture

  const camerasNow = () => camerasOf(pipeline).map(cameraNow);
  const isWaiting = (camera) => camera.status === "connecting";
  const isOut = (camera) => camera.status === "offline" || isSilent(pipeline.id, camera.id);
  const chosen = () => cameras.find((c) => c.id === cameraId) ?? null;
  const placeOf = (camera) => tiles(cameras.length)[cameras.indexOf(camera)] ?? null;
  const viewOf = (camera) => {
    const out = camera !== null && isOut(camera);
    const view = previewView({ state: pipeline.state, player: picture.state, offline: out, waiting: camera !== null && isWaiting(camera), current: isCurrent() });
    if (paused && pipeline.state === "RUNNING" && !out) return { picture: false, title: "Paused", text: "The scenario goes on. Press Play to see its picture again." };
    return view;
  };

  function keepLast() {
    const camera = chosen();
    if (camera && picture.state === "live" && !isOut(camera) && !isWaiting(camera)) keepPicture(video, placeOf(camera), camera.id);
  }

  const rebuildMessage = memo(message);
  const rebuildLine = memo(line);
  const rebuildProblem = memo(problem);
  const rebuildRun = memo(run);
  const rebuildOld = memo(old);
  function drawScreen() {
    if (!pipeline) return;
    const camera = chosen();
    const running = pipeline.state === "RUNNING";
    const out = camera !== null && isOut(camera) && isCurrent() && running;
    const view = viewOf(camera);
    const place = placeOf(camera);
    if (place) select(place);
    screen.style.setProperty("--ratio", String(place ? (place.width * pipeline.width) / (place.height * pipeline.height) : 16 / 9));
    screen.dataset.state = view.picture ? "live" : out || (pipeline.state === "ERROR" && isCurrent()) ? "bad" : "still";
    video.classList.toggle("covered", !view.picture);
    frame.classList.toggle("choosing", view.picture && pipeline.tracker_enabled);
    message.hidden = view.picture;
    setDisabled(full, !view.picture);
    pause.hidden = !running || !isCurrent() || out;
    setText(pause, paused ? "Play" : "Pause");
    setText(title, pipeline.name);
    page.title(pipeline.name);
    const kept = view.picture || !camera ? null : lastPicture(camera.id);
    rebuildOld([camera?.id, view.picture, Boolean(kept)], () => (kept ? copyOf(kept) : null));

    const hadFocus = message.contains(document.activeElement);
    rebuildMessage([view, pipeline.state, out && camera, Boolean(kept), controls.signature(), checking], () => messageOf(view, camera, out, Boolean(kept)));
    if (hadFocus && !message.contains(document.activeElement)) title.focus(); // its button has gone
    const label = view.picture ? { tone: "ok", label: "Running" } : running ? { tone: !isCurrent() ? "idle" : out ? "bad" : paused ? "ok" : "busy", label: view.title } : controls.status(pipeline);
    const since = isCurrent() && running && !out ? measured(pipeline.id)?.pipeline_uptime_seconds : null;
    rebuildLine([label, view.picture, picture.via, Number.isFinite(since) ? duration(since) : null], () => [
      statusLabel(Number.isFinite(since) && view.picture ? { ...label, label: `Running for ${duration(since)}` } : label),
      view.picture && picture.via === "hls" && h("span", {}, "Some seconds behind"),
    ]);
    const canStop = pipeline.state === "RUNNING" || pipeline.state === "STARTING" || pipeline.state === "STOPPING";
    rebuildRun([canStop, pipeline.state, controls.signature()], () => (canStop ? controls.main(pipeline) : null));
    rebuildProblem([pipeline.state, pipeline.last_error, pipeline.missing, cameras.map((c) => c.name), controls.signature()], () => controls.note(pipeline));
    for (const [part, layer] of layers) {
      // `place` is the part of the preview that shows this camera, in percent.
      if (layer) attempt(part, () => layer.show({ pipeline, camera, place, picture: view.picture, current: isCurrent() }));
    }
  }

  let checking = null; // the camera that is being asked
  async function check(camera) {
    checking = camera.id;
    drawScreen();
    try {
      const now = await api.checkCamera(camera.id);
      put("cameras", now);
      announce(`${now.name}: ${cameraStatus(now).label}`);
    } catch (error) {
      announce(describe(error).message);
    }
    checking = null;
    if (!page.signal.aborted) drawScreen();
  }

  function messageOf(view, camera, out, kept) {
    if (out) {
      const help = whatIsWrong(camera);
      return h(
        "div",
        { class: "big-problem" },
        openMark(),
        h(
          "div",
          {},
          h("p", { class: "screen-title" }, `${camera.name}: ${view.title.toLowerCase()}`),
          h("p", {}, `${help.wrong} ${help.check}`),
          help.keepsTrying && h("p", {}, "CoreVision tries again by itself, and the picture comes back alone."),
          h(
            "div",
            { class: "actions" },
            button(checking === camera.id ? "Checking" : "Check now", () => check(camera), { kind: "white large", disabled: checking !== null, "data-key": `c:${camera.id}:check` }),
            h("a", { class: "button glass large", href: `#/cameras/${camera.id}`, "data-key": `c:${camera.id}:edit` }, "Change its address"),
          ),
        ),
      );
    }
    const status = controls.status(pipeline);
    const canStart = ["CREATED", "STOPPED", "ERROR"].includes(pipeline.state) && isCurrent();
    const tone = pipeline.state === "RUNNING" || !isCurrent() ? "busy" : status.tone;
    return h(
      "div",
      { class: "big-state" },
      mark(isCurrent() ? tone : "idle", 104),
      h("p", { class: "screen-title" }, view.title),
      h("p", {}, view.text ?? (canStart ? (kept ? "This is the last picture. Start again whenever you want." : "The picture appears here after the start.") : "")),
      canStart && h("div", { class: "actions" }, controls.main(pipeline, "white large")),
    );
  }

  // ---- The cameras of this scenario

  const rebuildCameras = memo(choice);
  function drawCameras() {
    const each = cameras.map((c) => ({ id: c.id, name: c.name, out: isCurrent() && pipeline.state === "RUNNING" && isOut(c) }));
    choice.hidden = each.length < 2;
    rebuildCameras([each, cameraId], () =>
      h(
        "div",
        { class: "seg", role: "group", "aria-label": "Camera" },
        each.map(({ id, name, out }) =>
          h(
            "button",
            {
              type: "button",
              "aria-pressed": String(id === cameraId),
              "data-key": `t:${id}`,
              onClick: () => {
                show(id);
                announce(`${name} is shown`);
              },
            },
            out && mark("bad", 14),
            name,
            out && h("span", { class: "visually-hidden" }, ", no signal"),
          ),
        ),
      ),
    );
  }

  // ---- Below the picture

  const chosenObject = createChosenObject();
  const rebuildPanels = memo(panels);
  const kinds = h("div", { class: "lane-names" });
  const lanesPicture = h("canvas", { class: "lanes", role: "img", "aria-label": "Number of objects of each kind in view, last five minutes" });
  const lanesNote = h("p", { class: "quiet" });
  const values = Object.fromEntries(["class", "track_id", "score", "xyxy", "camera_id"].map((name) => [name, h("b", {})]));
  const code = h("pre", { class: "code" }, Object.entries(values).map(([name, value], i) => [i > 0 && "\n", `"${name}": `, value]));
  const codeNote = h("p", { class: "faint" });
  const nowPanels = [
    chosenObject.element,
    h("section", { class: "lane-panel" }, h("div", { class: "section-head" }, h("h2", {}, "In view, last 5 minutes"), h("span", { class: "faint" }, "Now")), lanesNote, h("div", { class: "lane-box" }, kinds, h("div", {}, lanesPicture))),
    h("section", {}, h("div", { class: "section-head" }, h("h2", {}, "Your program gets"), h("a", { href: "#/connect" }, "Connect")), code, codeNote),
  ];
  const rebuildKinds = memo(kinds);

  function drawBelow() {
    if (!pipeline) return;
    const camera = chosen();
    const running = pipeline.state === "RUNNING";
    const out = camera !== null && running && isCurrent() && isOut(camera);
    if (out) {
      rebuildPanels(["problem", camera, otherWork(), lastHeard(pipeline.id, camera.id) !== null], () => problemPanels(camera));
      return;
    }
    if (!running) {
      const model = store.models?.find((m) => m.id === pipeline.model_id) ?? null;
      if (!store.models) readModels();
      rebuildPanels(["settings", pipeline, cameras.map((c) => [c.id, c.name, cameraStatus(c, isCurrent())]), model, controls.signature(), isCurrent()], () => settingPanels(model));
      return;
    }
    rebuildPanels("now", () => nowPanels);
    const connection = feedState(pipeline.id).state;
    const lost = connection === "waiting" || connection === "refused";
    const all = lanes(pipeline.id, cameraId, { min: slider.score() });
    setText(lanesNote, lost ? "The connection is lost, so new objects are missing. Trying again." : all.length === 0 ? "Nothing so far. Objects appear here as soon as this camera sees them." : "");
    lanesNote.hidden = lanesNote.textContent === "";
    lanesPicture.hidden = all.length === 0;
    const inView = recent(pipeline.id, cameraId)?.detections.filter((d) => d.score >= slider.score()) ?? null;
    rebuildKinds(all.map(({ name }) => [name, inView && inView.filter((d) => d.class === name).length]), () =>
      all.map(({ name }) => h("div", {}, h("b", {}, inView ? String(inView.filter((d) => d.class === name).length) : "–"), h("span", {}, name))),
    );
    if (all.length > 0) drawLanes(lanesPicture, all);
    chosenObject.update();
  }

  function otherWork() {
    const model = store.models?.find((m) => m.id === pipeline.model_id);
    const others = (store.pipelines ?? []).filter((p) => p.id !== pipeline.id && p.state === "RUNNING" && !scenarioState(p).needsYou).length;
    const good = cameras.filter((c) => !isOut(c) && !isWaiting(c)).length;
    return [
      good > 0 && `${count(good, "other camera")} of this scenario`,
      others > 0 && `Your ${count(others, "other scenario")}`,
      feedState(pipeline.id).state === "open" && "Your program stays connected",
      model?.status === "available" && `Model ${model.name} is ready`,
    ].filter(Boolean);
  }

  const facts = (rows) => h("dl", { class: "facts" }, rows.map(([name, value, tone]) => h("div", {}, h("dt", {}, name), h("dd", { class: tone }, value))));

  function problemPanels(camera) {
    const heard = lastHeard(pipeline.id, camera.id);
    const works = otherWork();
    const technical = h("p", { class: "code" }, `${camera.rtsp_url} ${camera.status_reason ?? "no video received"}`);
    return [
      h("section", {}, h("h2", {}, "What happened"), facts([["Last picture", heard ? clock(heard) : "None since you opened this page"], ["Last answer", whatIsWrong(camera).wrong, "warning"]])),
      h("section", {}, h("h2", {}, "What still works"), works.length > 0 ? h("ul", { class: "works" }, works.map((text) => h("li", {}, statusLabel({ tone: "ok", label: text })))) : h("p", { class: "quiet" }, "Nothing else runs now.")),
      h("section", {}, h("h2", {}, "For a technician"), technical, copyButton("Copy details", technical, "The details are copied")),
    ];
  }

  function settingPanels(model) {
    const what = looksFor(model);
    const pictures = (model?.classes ?? []).filter(pictureOfKind).slice(0, 3);
    return [
      h(
        "section",
        {},
        h("h2", {}, cameras.length === 1 ? "Camera" : "Cameras"),
        cameras.length === 0 ? h("p", { class: "quiet" }, "None") : h("ul", { class: "plain" }, cameras.map((c) => h("li", {}, h("a", { href: `#/cameras/${c.id}` }, c.name), statusLabel(cameraStatus(c, isCurrent()))))),
      ),
      h(
        "section",
        {},
        h("h2", {}, "Model"),
        pictures.length > 0 && h("div", { class: "kind-pictures" }, pictures.map((name) => copyOf(pictureOfKind(name)))),
        h("p", {}, h("b", {}, model?.name ?? "Not known now")),
        model && h("p", { class: "quiet" }, what.text),
        model && model.status !== "available" && h("p", { class: "reason" }, modelStatus(model.status, isCurrent()).reason),
      ),
      h("section", {}, h("h2", {}, "This scenario"), h("p", { class: "quiet" }, isCurrent() ? "Its settings are kept while it is stopped." : "It can be changed when CoreVision answers again."), h("div", { class: "actions" }, controls.others(pipeline).slice(1))),
    ];
  }

  // ---- The object that the page is about

  function createChosenObject() {
    let followed = null; // { camera_id, track_id }, for everyone who watches
    let mine = false; // chosen in this browser
    let touchedAt = -Infinity;
    let seenAt = 0;
    let track = null; // of the object that is shown
    let sure = []; // how sure the model was of it
    let failed = null;
    const cut = h("canvas", { width: 348, height: 348, "aria-hidden": "true" });
    const kind = h("p", { class: "faint" });
    const name = h("h2", {});
    const score = h("span", {});
    const spark = h("canvas", { class: "spark", role: "img", "aria-label": "How sure the model was of this object" });
    const number = h("dd", {});
    const age = h("dd", {});
    const size = h("dd", {});
    const another = button("Follow", () => {
      const event = recent(pipeline.id, cameraId);
      // The first press takes the object that is shown here, every other one goes on from there.
      const shown = event?.detections.find((d) => d.track_id === track && Number.isInteger(track));
      const found = (here() === null && shown) || (event && next(event.detections, here(), slider.score()));
      if (found) choose(found);
    }, { kind: "small", "data-key": "follow" });
    const stop = button("Stop following", () => choose(null), { kind: "small", "data-key": "unfollow" });
    const words = h("p", { class: "quiet", role: "status" });
    const known = h("div", { class: "object-words" }, h("div", { class: "object-name" }, name, score), spark, h("dl", { class: "facts" }, h("div", {}, h("dt", {}, "Number"), number), h("div", {}, h("dt", {}, "In view"), age), h("div", {}, h("dt", {}, "Size"), size)));
    const element = h("section", { class: "object", "aria-label": "One object" }, h("div", { class: "cut" }, cut), h("div", { class: "object-side" }, kind, known, words, h("div", { class: "actions" }, another, stop)));

    const here = () => (followed?.camera_id === cameraId ? followed.track_id : null);

    async function choose(object) {
      const id = pipeline.id;
      followed = object && { camera_id: cameraId, track_id: object.track_id };
      mine = followed !== null;
      touchedAt = seenAt = Date.now();
      failed = null;
      announce(object ? `Following ${object.class}, number ${object.track_id}` : "Following ended");
      update();
      try {
        await api.setDisplay(id, { follow: followed });
      } catch (error) {
        followed = null;
        mine = false;
        failed = describe(error).message;
        if (!page.signal.aborted) update();
      }
    }

    function update() {
      if (!pipeline) return;
      const event = recent(pipeline.id, cameraId);
      const found = pick(event?.detections ?? [], { followed: here(), before: track, min: slider.score() });
      const now = Date.now();
      if (found) seenAt = now;
      else if (here() !== null && mine && now - seenAt > LEFT) {
        choose(null);
        return;
      }
      stop.hidden = here() === null;
      another.hidden = !pipeline.tracker_enabled;
      setDisabled(another, !event || next(event.detections, null, slider.score()) === null);
      setText(another, here() === null ? "Follow" : "Next");
      another.setAttribute("aria-label", here() === null ? "Follow this object" : "Follow the next object");
      setText(kind, here() === null ? "Most sure now" : "Followed, for everyone");
      known.hidden = !found;
      element.classList.toggle("nothing", !found);
      setText(words, failed ?? (found ? "" : here() !== null ? "It is not in view now." : "No object in view."));
      words.hidden = words.textContent === "";
      if (!found) return;
      if (found.track_id !== track || track === null) sure = found.track_id === track ? sure : [];
      track = found.track_id;
      sure.push(found.score);
      if (sure.length > 120) sure.shift();
      setText(name, found.class);
      setText(score, percent(found.score));
      setText(number, track === null ? "None" : String(track));
      const first = track === null ? null : sightingOf(pipeline.id, cameraId, track)?.first;
      setText(age, first ? duration(Math.max(0, event.ts - first)) : "–");
      const [left, top, right, bottom] = found.xyxy;
      setText(size, `${Math.round(right - left)} × ${Math.round(bottom - top)}`);
      drawSpark(spark, sure);
      setText(values.class, `"${found.class}"`);
      setText(values.track_id, String(found.track_id));
      setText(values.score, found.score.toFixed(2));
      setText(values.xyxy, `[${found.xyxy.map(Math.round).join(", ")}]`);
      setText(values.camera_id, String(event.camera_id));
      setText(codeNote, pipeline.infer_interval === 0 ? "Sent for every picture" : `Sent for one of ${pipeline.infer_interval + 1} pictures`);
    }

    return {
      element,
      update,
      choose,
      reset() {
        track = null;
        sure = [];
        failed = null;
      },
      // The picture is a little behind the events, so the cut-out takes the event about the picture.
      paint(place) {
        const event = shownEvent(pipeline.id, cameraId);
        const found = event && pick(event.detections, { followed: here(), before: track, min: slider.score() });
        if (found) cutInto(cut, video, place, found.xyxy, event);
      },
      // Somebody else can follow something too.
      adopt(value) {
        if (Date.now() - touchedAt < 3000) return;
        const same = value?.track_id === followed?.track_id && value?.camera_id === followed?.camera_id;
        if (same) return;
        followed = value ?? null;
        mine = false;
        update();
      },
    };
  }

  // A click on an object in the picture follows it.
  frame.addEventListener("click", (event) => {
    const camera = chosen();
    if (!pipeline?.tracker_enabled || !camera || video.classList.contains("covered")) return;
    const about = shownEvent(pipeline.id, camera.id);
    if (!about?.frame_width) return;
    const box = frame.getBoundingClientRect();
    const scale = Math.min(box.width / about.frame_width, box.height / about.frame_height);
    const x = (event.clientX - box.left - (box.width - about.frame_width * scale) / 2) / scale;
    const y = (event.clientY - box.top - (box.height - about.frame_height * scale) / 2) / scale;
    const object = at(about.detections, x, y, slider.score());
    if (object && Number.isInteger(object.track_id)) chosenObject.choose(object);
  });

  // ---- How sure

  function createSlider() {
    let value = null; // whole percent, null until the pipeline is known
    let touchedAt = -Infinity;
    let sending = false;
    let waiting = null; // the score to send next
    let failed = false;
    const input = h("input", { type: "range", id: "how-sure", step: 1, max: 100, "aria-describedby": "how-sure-hint", onInput });
    const shown = h("span", { class: "amount" }); // not an output: the slider says its value itself
    const hint = h("p", { class: "hint", id: "how-sure-hint" });
    const element = h("div", { class: "glass slider" }, h("label", { for: "how-sure" }, "At least ", shown, " sure"), input, hint);

    const lowest = () => lowestPercent(pipeline.threshold);

    function set(next) {
      value = Math.max(next, lowest());
      input.min = String(lowest());
      input.value = String(value);
      input.setAttribute("aria-valuetext", `At least ${value}% sure`);
      shown.textContent = `${value}%`;
    }

    function onInput() {
      touchedAt = Date.now();
      set(Number(input.value));
      drawBelow();
      waiting = toScore(value, pipeline.threshold);
      send();
    }

    async function send() {
      if (sending) return;
      sending = true;
      const { id } = pipeline;
      while (waiting !== null && !page.signal.aborted) {
        const score = waiting;
        waiting = null;
        try {
          await api.setDisplay(id, { min_score: score });
          failed = false;
        } catch {
          failed = true;
        }
        await new Promise((resolve) => setTimeout(resolve, 150)); // while dragging, not every step
      }
      waiting = null;
      sending = false;
      if (pipeline) words();
    }

    function words() {
      const text = failed
        ? "The picture could not be changed. Move the slider again."
        : `${lowest()}% is the lowest for this scenario. The picture changes after a moment, for everyone who watches.`;
      setText(hint, text);
      hint.className = failed ? "hint failed" : "hint visually-hidden";
    }

    return {
      element,
      score: () => (value === null ? pipeline.threshold : toScore(value, pipeline.threshold)),
      update() {
        element.hidden = pipeline.state !== "RUNNING";
        if (value === null || pipeline.state !== "RUNNING" || value < lowest()) set(lowest());
        input.disabled = lowest() >= 100;
        words();
      },
      // Somebody else can move it too.
      adopt(score) {
        if (!Number.isFinite(score) || sending || Date.now() - touchedAt < 3000) return;
        const next = Math.round(score * 100);
        if (next !== value) {
          set(next);
          drawBelow();
        }
        failed = false; // this is what the picture shows
        words();
      },
    };
  }

  // ---- Clocks

  function paint() {
    if (document.hidden || pipeline?.state !== "RUNNING" || picture.state !== "live" || paused) return;
    const camera = chosen();
    if (camera && !isOut(camera) && !isWaiting(camera)) chosenObject.paint(placeOf(camera));
  }

  // For the other pages: the last picture of each camera, and cut-outs of what is seen.
  function keepAll() {
    if (picture.state !== "live" || paused) return;
    cameras.forEach((camera) => {
      if (isOut(camera) || isWaiting(camera)) return;
      keepPicture(video, placeOf(camera), camera.id);
      keepCuts(video, placeOf(camera), pipeline, camera.id, (id, track) => keyOf(pipeline.id, id, track));
    });
  }

  addLayers();
  page.onLeave(subscribe(update));
  page.poll(async () => {
    if (pipeline?.state !== "RUNNING") return;
    const metrics = await api.metrics(pipeline.id, page.signal);
    setMeasured(pipeline.id, metrics);
    slider.adopt(metrics.display_min_score);
    chosenObject.adopt(metrics.display_follow ?? null);
  }, 2000);
  const painter = setInterval(paint, 125);
  const ticker = setInterval(() => {
    if (document.hidden) {
      if (inBackground()) follow(null);
      return;
    }
    if (!pipeline) return;
    follow(paused ? null : pipeline);
    cameras = camerasNow();
    drawCameras();
    drawScreen();
    drawBelow();
    if (pipeline.state === "RUNNING") keepAll();
  }, 500);
  page.onLeave(() => {
    clearInterval(painter);
    clearInterval(ticker);
    follow(null);
  });
}
