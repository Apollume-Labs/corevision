// The logo, which also shows the state of things, and the line icons.

const SVG = "http://www.w3.org/2000/svg";

export function svg(tag, attributes = {}, ...children) {
  const element = document.createElementNS(SVG, tag);
  for (const [name, value] of Object.entries(attributes)) {
    if (value !== null && value !== undefined) element.setAttribute(name, value);
  }
  element.append(...children.filter(Boolean));
  return element;
}

const FRAME = "M100 0H0V100H100V72H82V82H18V18H82V28H100Z";
const CORE = {
  ok: "M34 34H66V66H34Z", // full: it runs
  busy: "M34 50H66V66H34Z", // half: it is on its way
  idle: null, // empty: it is stopped
  bad: "M42 30H58V54H42ZM42 60H58V72H42Z",
};

// The logo in the shape of a state: its shape says the same as its colour. `tone` as in status.js.
export function mark(tone, size = 16) {
  const core = CORE[tone.split(" ")[0]] ?? null;
  return svg("svg", { class: "mark", viewBox: "0 0 100 100", width: size, height: size, "aria-hidden": "true" }, svg("path", { d: FRAME }), core && svg("path", { d: core }));
}

export const logo = (size = 22) =>
  svg("svg", { class: "logo", viewBox: "0 0 100 100", width: size, height: size, "aria-hidden": "true" }, svg("path", { d: FRAME }), svg("path", { d: "M36 36H64V64H36Z" }));

// The large logo of a problem: its core has left the frame.
export const openMark = () =>
  svg("svg", { class: "open-mark", viewBox: "0 0 118 100", "aria-hidden": "true" }, svg("path", { d: FRAME }), svg("path", { class: "core", d: "M44 34H118V66H44Z" }));

const ICONS = {
  home: "M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z",
  events: "M4 6h16M4 12h10M4 18h13",
  model: "M12 3l8 4.5v9L12 21l-8-4.5v-9zM4 7.5l8 4.5 8-4.5M12 12v9",
  camera: "M3 7h12v10H3zM15 11l6-3v8l-6-3",
  plug: "M8 3v5M16 3v5M6 8h12v3a6 6 0 0 1-12 0zM12 17v4",
  pulse: "M3 12h4l3-7 4 14 3-7h4",
  user: "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 20c1-4 4-5.5 8-5.5s7 1.5 8 5.5",
  search: "M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14zM16 16l5 5",
  plus: "M12 5v14M5 12h14",
  full: "M9 4H4v5M15 4h5v5M9 20H4v-5M15 20h5v-5",
  sun: "M12 16a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM12 2v3M12 19v3M2 12h3M19 12h3M5 5l2 2M17 17l2 2M5 19l2-2M17 7l2-2",
  copy: "M9 9h11v11H9zM5 15H4V4h11v1",
  right: "M9 5l7 7-7 7",
  left: "M15 5l-7 7 7 7",
  gear: "M4 7h9M19 7h1M4 17h1M11 17h9M16 4v6M8 14v6",
  more: "M5 11a1 1 0 1 0 0 2 1 1 0 0 0 0-2M12 11a1 1 0 1 0 0 2 1 1 0 0 0 0-2M19 11a1 1 0 1 0 0 2 1 1 0 0 0 0-2",
};

export const icon = (name, size = 17, width = 1.8) =>
  svg(
    "svg",
    { class: "icon", viewBox: "0 0 24 24", width: size, height: size, fill: "none", stroke: "currentColor", "stroke-width": width, "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true" },
    svg("path", { d: ICONS[name] }),
  );

// The corners around an object, in a picture of 1600 x 900. For still pictures only: the video part draws
// the ones of live video.
export function corners(boxes, followed = 0) {
  return svg(
    "svg",
    { class: "corners", viewBox: "0 0 1600 900", preserveAspectRatio: "xMidYMid slice", "aria-hidden": "true" },
    ...boxes.flatMap(([left, top, right, bottom], i) => {
      const [x, y, X, Y] = [left * 1600, top * 900, right * 1600, bottom * 900];
      const q = Math.min(X - x, Y - y) * 0.24;
      const lines = `M${x + q} ${y}H${x}V${y + q}M${X - q} ${y}H${X}V${y + q}M${x + q} ${Y}H${x}V${Y - q}M${X - q} ${Y}H${X}V${Y - q}`;
      return [
        i === followed && svg("rect", { x, y, width: X - x, height: Y - y }),
        svg("path", { d: lines, class: i === followed ? "followed" : null }),
      ];
    }),
  );
}
