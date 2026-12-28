import { h, memo, setText } from "../dom.js";
import { cameraNow, feedState, inBackground, isSilent, keyOf, seen } from "../feed.js";
import { icon, mark } from "../icons.js";
import { copyOf, createPictures, cutOf } from "../pictures.js";
import { sortPipelines } from "../status.js";
import { refresh, store, subscribe } from "../store.js";
import { bar, button, copyButton, empty, errorNote, loading, statusLabel } from "../widgets.js";

const secure = location.protocol === "https:";
const WAYS = [
  {
    name: "Live events",
    text: "Every object, the moment it is seen",
    icon: "events",
    language: "Python",
    address: (id) => `${secure ? "wss" : "ws"}://${location.host}/ws/pipelines/${id}/events`,
    code: (address) => `# pip install websockets
import asyncio, json, os, websockets

async def main():
    url = "${address}"
    login = {"Authorization": f"Bearer {os.environ['TOKEN']}"}
    async with websockets.connect(url, additional_headers=login) as ws:
        async for message in ws:
            seen = json.loads(message)
            print(seen)  # your product starts here

asyncio.run(main())`,
  },
  {
    name: "API",
    text: "Read and control everything",
    icon: "plug",
    language: "In a terminal",
    address: () => `${location.origin}/api/v1/pipelines`,
    code: (address, id) => `# every scenario, with its state
curl ${address} \\
  -H "Authorization: Bearer $TOKEN"

# start one
curl -X POST ${address}/${id}/start \\
  -H "Authorization: Bearer $TOKEN"`,
  },
  {
    name: "Metrics",
    text: "For Prometheus and Grafana",
    icon: "pulse",
    language: "prometheus.yml",
    address: () => `${location.origin}/metrics`,
    code: () => `scrape_configs:
  - job_name: corevision
    scheme: ${secure ? "https" : "http"}
    authorization:
      credentials_file: /etc/prometheus/corevision-token
    static_configs:
      - targets: ["${location.host}"]

# then add Prometheus as a source in Grafana`,
  },
  {
    name: "Live video",
    text: "The picture with its marks",
    icon: "camera",
    language: "In a video player",
    address: (id, pipeline) => `rtsp://${location.hostname}:${pipeline?.output_rtsp_port ?? 8600}/live`,
    code: (address) => `# only on the computer that runs CoreVision
ffplay -rtsp_transport tcp ${address}

# or open the address in VLC`,
  },
];
const IDEAS = [
  ["yard", "Gate log", "Which trucks came, and when"],
  ["belts", "Stock counter", "How many parcels passed today"],
  ["bolts", "Parts check", "A light goes on when a part is missing"],
];

// How other programs get what CoreVision sees.
export default function connect(root, page) {
  let way = WAYS[0];
  const choice = h("select", { id: "scenario", onChange: draw });
  const ways = h("div", {});
  const language = h("h2", {});
  const address = h("p", { class: "code address" });
  const code = h("pre", { class: "code block", tabindex: "0", "aria-label": "Example" });
  const which = h("div", { class: "tools" }, h("label", { for: "scenario" }, "Results of"), choice);
  const arriving = h("div", {});
  const state = h("span", {});
  const rebuildWays = memo(ways);
  const rebuildChoice = memo(choice);
  const rebuildArriving = memo(arriving);
  const rebuildState = memo(state);
  const body = h("div", { class: "fill" }, loading("Loading"));
  const rebuild = memo(body);
  const pictures = createPictures(root, () => {});
  const layout = h(
    "div",
    { class: "connect" },
    h("section", { class: "ways" }, h("h2", {}, "Four ways out"), ways),
    h("section", { class: "example" }, h("div", { class: "section-head" }, language, which), address, h("div", { class: "actions" }, copyButton("Copy the address", address, "The address is copied"), copyButton("Copy the code", code, "The code is copied")), code, h("p", { class: "quiet" }, "Keep your token in the environment of your program, not in its code. A token that can only look is enough to read results.")),
    h("aside", { class: "arriving" }, h("div", { class: "section-head" }, h("h2", {}, "Arriving now"), state), arriving),
    h("section", { class: "ideas" }, h("h2", {}, "What you can build on top"), h("div", { class: "idea-row" }, IDEAS.map(([picture, name, text]) => h("div", { class: "idea onpic" }, h("img", { src: `img/${picture}.jpg`, alt: "", loading: "lazy" }), h("div", {}, h("b", {}, name), h("p", {}, text)))))),
  );
  root.append(
    bar(h("h1", { tabindex: "-1" }, "Connect"), h("p", { class: "quiet" }, "CoreVision sees. Your own program decides what happens next."), h("a", { class: "button", href: "openapi.json" }, "API description"), h("a", { class: "button primary", href: "#/account" }, "Make a token")),
    body,
  );

  function draw() {
    if (!store.pipelines) {
      if (store.error) rebuild(["error", store.error.message], () => h("div", { class: "simple" }, errorNote(store.error, { retry: refresh })));
      return;
    }
    rebuild("page", () => layout);
    rebuildWays(way.name, () =>
      WAYS.map((w) =>
        button([icon(w.icon, 18), h("span", {}, h("b", {}, w.name), h("span", { class: "quiet" }, w.text))], () => ((way = w), draw()), { kind: "way", "aria-pressed": String(w === way), "data-key": `way:${w.name}` }),
      ),
    );
    const list = sortPipelines(store.pipelines);
    const before = choice.value;
    rebuildChoice(list.map((p) => [p.id, p.name]), () => list.map((p) => h("option", { value: p.id }, p.name)));
    if (list.some((p) => String(p.id) === before)) choice.value = before;
    which.hidden = list.length === 0;
    const pipeline = list.find((p) => String(p.id) === choice.value) ?? null;
    const id = pipeline?.id ?? 1;
    setText(language, way.language);
    setText(address, way.address(id, pipeline));
    setText(code, way.code(way.address(id, pipeline), id));

    pictures.follow(pipeline?.state === "RUNNING" ? [pipeline] : []);
    const open = pipeline?.state === "RUNNING" && feedState(pipeline.id).state === "open";
    rebuildState(open, () => statusLabel(open ? { tone: "ok", label: "Connected" } : { tone: "idle", label: "Nothing to send" }));
    const rows = pipeline ? seen([pipeline]).slice(0, 6) : [];
    rebuildArriving(rows.map((s) => [s.key, s.class, s.track, s.score.toFixed(2), Boolean(cutOf(s.key))]), () =>
      rows.length === 0
        ? empty("Nothing yet", "The newest objects appear here while the scenario runs.")
        : h("ol", {}, rows.map((s) => h("li", {}, h("span", { class: "event-cut" }, cutOf(s.key) ? copyOf(cutOf(s.key)) : mark("idle", 22)), h("pre", { class: "code" }, `"class": "${s.class}"\n"track_id": ${s.track ?? "null"}\n"score": ${s.score.toFixed(2)}`)))),
    );
  }

  page.onLeave(subscribe(draw));
  const ticker = setInterval(() => {
    if (document.hidden) {
      if (inBackground()) pictures.follow([]);
      return;
    }
    draw();
    pictures.keep((store.pipelines ?? []).filter((p) => p.state === "RUNNING"), (p, c) => cameraNow(c).status === "online" && !isSilent(p.id, c.id), (p, c, track) => keyOf(p.id, c, track));
  }, 1000);
  page.onLeave(() => {
    clearInterval(ticker);
    pictures.stop();
  });
}
