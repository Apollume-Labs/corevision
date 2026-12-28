// A harbour at night, drawn twice: as the eye sees it, and as it looks through the glass. The round glass
// follows the pointer, and wanders by itself when there is none. Decoration only, hidden from screen readers.

import { h } from "./dom.js";

const SVG = "http://www.w3.org/2000/svg";
const WIDTH = 1600;
const HEIGHT = 1000;
const SEA = 610; // where the water begins
const RADIUS = 215;

function s(tag, attributes = {}, ...children) {
  const element = document.createElementNS(SVG, tag);
  for (const [name, value] of Object.entries(attributes)) element.setAttribute(name, value);
  element.append(...children);
  return element;
}

// Where the glass goes by itself, and what it finds there.
const FOUND = [
  { name: "boat", box: [585, 398, 270, 262] },
  { name: "ship", box: [1010, 498, 372, 132] },
  { name: "person", box: [349, 512, 44, 100] },
  { name: "bird", box: [860, 236, 112, 58] },
];

const EYE = {
  sky: ["#04061a", "#0d1450"], water: ["#0a1046", "#04061a"], moon: "#3a46b8", star: "#4653c8", far: "#0a1040",
  land: "#050820", wall: "#0b1144", light: "#2a37a8", sail: "#121a5e", shade: "#0c1248", hull: "#070b2c", glint: "#1b2680",
  ship: "#080d34", load: ["#0d1550", "#101a60", "#0b1248"], bird: "#26329a",
};
const GLASS = {
  sky: ["#4d63ff", "#ffc9b8"], water: ["#8796ff", "#2433e6"], moon: "#fff8ec", star: "#ffffff", far: "#7f8cf5",
  land: "#1a2399", wall: "#fff4ea", light: "#ff8469", sail: "#fffaf2", shade: "#c9d0ff", hull: "#ff8469", glint: "#ffe3d6",
  ship: "#141b7a", load: ["#ff8469", "#fff4ea", "#5fe0c0"], bird: "#ffffff",
};

const gradient = (id, [top, bottom]) =>
  s("linearGradient", { id, x1: 0, y1: 0, x2: 0, y2: 1 }, s("stop", { offset: 0, "stop-color": top }), s("stop", { offset: 1, "stop-color": bottom }));

// The same places every time, so that both pictures fit on each other.
function* scattered(count) {
  let seed = 7;
  const next = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  for (let i = 0; i < count; i++) yield [next(), next(), next()];
}

function harbour(c, id) {
  const path = (d, fill, more = {}) => s("path", { d, fill, ...more });
  const rect = (x, y, width, height, fill, more = {}) => s("rect", { x, y, width, height, fill, ...more });
  const stars = [...scattered(90)].map(([x, y, r]) => s("circle", { cx: x * WIDTH, cy: y * (SEA - 130), r: 0.8 + r * 1.7, fill: c.star }));
  const glints = [...scattered(70)].map(([x, y, w]) => {
    const down = y * y;
    const width = 14 + w * 90 * (0.3 + down);
    return rect(1130 + (x - 0.5) * (120 + down * 620) - width / 2, SEA + 8 + down * (HEIGHT - SEA), width, 2 + down * 5, c.glint, { rx: 3 });
  });
  const boxes = [];
  for (let level = 0; level < 3; level++) {
    for (let i = 0; i < 7 - level; i++) boxes.push(rect(1118 + i * 30 + level * 12, 566 - level * 19, 28, 17, c.load[(i * 2 + level) % 3]));
  }
  return s(
    "g",
    {},
    s("defs", {}, gradient(`${id}-sky`, c.sky), gradient(`${id}-water`, c.water)),
    rect(0, 0, WIDTH, SEA, `url(#${id}-sky)`),
    ...stars,
    s("circle", { cx: 1130, cy: 215, r: 92, fill: c.moon }),
    path(`M0 ${SEA}V560q90-34 190-20t210-22q120-26 230 24t240-6q150-40 290 4t240-10q110-26 200 14V${SEA}Z`, c.far),
    rect(0, SEA, WIDTH, HEIGHT - SEA, `url(#${id}-water)`),
    ...glints,
    // a ship with its load
    path("M1020 584h352l-22 44H1052Z", c.ship),
    rect(1040, 520, 52, 66, c.wall),
    rect(1034, 508, 64, 14, c.ship),
    rect(1048, 534, 36, 9, c.light),
    ...boxes,
    // a sailing boat
    path("M722 412v202h-124q86-74 124-202Z", c.shade),
    path("M734 424q74 96 96 190h-96Z", c.sail),
    rect(725, 404, 6, 226, c.hull),
    path("M594 626h252q-24 32-62 32H664q-44 0-70-32Z", c.hull),
    // the light on the rock, and who keeps watch
    path("M0 1000V640q60-34 130-30t150-4q70 8 128 6 46 34 76 110t96 150q40 60 60 128Z", c.land),
    path("M168 612 186 330h68l18 282Z", c.wall),
    path("M176 486h88l4 58h-96ZM182 394h76l3 42h-82Z", c.light),
    rect(172, 316, 96, 16, c.land),
    rect(190, 268, 60, 50, c.light),
    path("M180 270q40-56 80 0Z", c.land),
    s("circle", { cx: 371, cy: 530, r: 11, fill: c.wall }),
    path("M356 608q-4-62 15-64t15 64Z", c.light),
    path("M864 262q26-24 52 8 24-34 54-12-34-4-52 28-18-32-54-24Z", c.bird),
  );
}

export function createScene() {
  const boxes = FOUND.map(({ name, box: [x, y, width, height] }) =>
    s(
      "g",
      { class: "found" },
      s("rect", { x, y, width, height, fill: "none", stroke: "#ff8469", "stroke-width": 4 }),
      s("rect", { x: x - 2, y: y - 32, width: 26 + name.length * 13, height: 32, fill: "#ff8469" }),
      s("text", { x: x + 10, y: y - 10, fill: "#120a1c" }, name),
    ),
  );
  const hole = s("circle", { r: RADIUS });
  const rim = s("g", {}, s("circle", { r: RADIUS + 9, class: "rim" }), s("circle", { r: RADIUS - 1, class: "rim-inside" }), s("path", { d: `M150 128A${RADIUS - 18} ${RADIUS - 18} 0 0 1 20 196`, class: "rim-shine" }));
  const picture = s(
    "svg",
    { viewBox: `0 0 ${WIDTH} ${HEIGHT}`, preserveAspectRatio: "xMidYMid slice" },
    s("defs", {}, s("clipPath", { id: "through-the-glass" }, hole)),
    harbour(EYE, "eye"),
    s("g", { "clip-path": "url(#through-the-glass)" }, harbour(GLASS, "glass"), ...boxes),
    rim,
  );
  const element = h("div", { class: "scene", "aria-hidden": "true" }, picture);

  let at = [720, 520];
  let wanted = null; // where the pointer is
  let frame = 0;
  const still = matchMedia("(prefers-reduced-motion: reduce)");

  function place([x, y]) {
    hole.setAttribute("cx", x.toFixed(1));
    hole.setAttribute("cy", y.toFixed(1));
    rim.setAttribute("transform", `translate(${x.toFixed(1)} ${y.toFixed(1)})`);
  }

  // From one find to the next, with a rest at each.
  function own(now) {
    const step = now / 5200;
    const middle = ({ box: [x, y, width, height] }) => [x + width / 2, y + height / 2];
    const from = middle(FOUND[Math.floor(step) % FOUND.length]);
    const to = middle(FOUND[(Math.floor(step) + 1) % FOUND.length]);
    const part = Math.min(1, Math.max(0, ((step % 1) - 0.45) / 0.55));
    const smooth = part * part * (3 - 2 * part);
    return from.map((v, i) => v + (to[i] - v) * smooth);
  }

  const begun = performance.now();
  function move(now) {
    frame = requestAnimationFrame(move);
    if (element.offsetParent === null) return;
    const to = wanted ?? own(Math.max(0, now - begun));
    at = at.map((v, i) => v + (to[i] - v) * 0.09);
    place(at);
  }

  function onMove(event) {
    if (event.pointerType === "touch") return;
    const matrix = picture.getScreenCTM();
    if (!matrix) return;
    const { x, y } = new DOMPoint(event.clientX, event.clientY).matrixTransform(matrix.inverse());
    const box = element.getBoundingClientRect();
    const inside = event.clientX >= box.left && event.clientX <= box.right && event.clientY >= box.top && event.clientY <= box.bottom;
    wanted = inside ? [x, y] : null;
  }

  function begin() {
    cancelAnimationFrame(frame);
    place(at);
    if (!still.matches) frame = requestAnimationFrame(move);
  }
  window.addEventListener("pointermove", onMove, { passive: true });
  still.addEventListener("change", begin);
  begin();

  return {
    element,
    stop() {
      cancelAnimationFrame(frame);
      window.removeEventListener("pointermove", onMove);
      still.removeEventListener("change", begin);
      element.remove();
    },
  };
}
