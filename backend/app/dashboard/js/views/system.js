import { h, memo, setText } from "../dom.js";
import { statusLabel } from "../widgets.js";

export default function system(root, page) {
  const body = h("div", {});
  const draw = memo(body);
  const product = h("span", {});
  root.append(
    h("h1", { tabindex: "-1" }, "System"),
    h("p", { class: "lead" }, "Whether each part of CoreVision works."),
    body,
    h("p", { class: "about" }, product, " by Apollume, created by Zakariae Mrabet. ", h("a", { href: "openapi.json" }, "API description (OpenAPI)")),
  );
  page.onLeave(
    page.health.subscribe(() => {
      const { version } = page.health;
      setText(product, version ? `CoreVision ${version}` : "CoreVision");
      const items = page.health.items();
      draw(items, () =>
        h(
          "ul",
          { class: "lenses" },
          items.map((item) =>
            h("li", { class: `lens ${item.tone}` }, h("div", { class: "lens-glass" }, h("h2", {}, item.name), statusLabel(item)), item.note && h("p", { class: "quiet" }, item.note)),
          ),
        ),
      );
    }),
  );
}
