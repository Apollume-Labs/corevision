import { h, memo } from "../dom.js";
import { count } from "../format.js";
import { icon } from "../icons.js";
import { chooseLook, chosenLook, LOOKS } from "../look.js";
import { readModels, store, subscribe } from "../store.js";
import { segments } from "../widgets.js";

// On a phone: everything that has no place of its own at the bottom.
export default function more(root, page) {
  const list = h("div", {});
  const look = h("div", { class: "more-look" });
  root.append(h("div", { class: "bar" }, h("h1", { tabindex: "-1" }, "More")), list, look);
  const rebuild = memo(list);

  function draw() {
    const wrong = page.health.items().filter((item) => item.tone === "bad").length;
    const off = (store.cameras ?? []).filter((c) => c.enabled && c.status === "offline").length;
    const rows = [
      ["Cameras", !store.cameras ? "" : off > 0 ? `${off} of ${count(store.cameras.length, "camera")} did not answer` : count(store.cameras.length, "camera"), "/cameras", "camera", off > 0],
      ["Models", store.models ? count(store.models.length, "model") : "What CoreVision can see", "/models", "model"],
      ["Connect", "Addresses for your program", "/connect", "plug"],
      ["System", wrong > 0 ? `${wrong} not working` : "Whether each part works", "/system", "pulse", wrong > 0],
      ["Account", "Password, tokens, log out", "/account", "user"],
      ...page.extensions.navigation().map(({ label, address }) => [label, "", address, "right"]),
    ];
    rebuild(rows, () =>
      h(
        "ul",
        { class: "more-list" },
        rows.map(([name, text, address, picture, bad]) =>
          h("li", {}, h("a", { href: `#${address}`, "data-key": address }, icon(picture, 21), h("span", {}, h("b", {}, name), text && h("span", { class: bad ? "warning" : "quiet" }, text)), icon("right", 18))),
        ),
      ),
    );
  }
  const drawLook = memo(look);
  const looks = () => drawLook(chosenLook(), () => [h("h2", {}, "Look"), segments("Look", LOOKS, chosenLook(), (name) => (chooseLook(name), looks()), "look")]);
  looks();
  if (!store.models) readModels();
  page.onLeave(subscribe(draw));
  page.onLeave(page.health.subscribe(draw));
}
