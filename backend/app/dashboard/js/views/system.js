import { h, memo } from "../dom.js";
import { statusLabel } from "../widgets.js";

export default function system(root, page) {
  const body = h("div", {});
  const draw = memo(body);
  root.append(
    h("h1", { tabindex: "-1" }, "System"),
    h("p", { class: "lead" }, "Whether each part of Nightglass works."),
    body,
    h("p", { class: "about" }, `Nightglass ${page.health.version ?? ""} by Apollume, created by Zakariae Mrabet. `, h("a", { href: "docs" }, "API reference")),
  );
  page.onLeave(
    page.health.subscribe(() => {
      const items = page.health.items();
      draw(items, () =>
        h(
          "ul",
          { class: "rows" },
          items.map((item) =>
            h("li", { class: "row" }, h("div", { class: "row-main" }, h("h2", {}, item.name), item.note && h("p", { class: "quiet" }, item.note)), statusLabel(item)),
          ),
        ),
      );
    }),
  );
}
