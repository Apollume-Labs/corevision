// The pages of the example, see tests/example_extension/__init__.py. Served by the backend, the kit is at
// ../../js/extension-kit.js, so an extension gets it as an argument and never needs to know the address.
export default ({ button, h, setText, subscribe }) => ({
  navigation: [{ label: "Notes", address: "/notes" }],
  routes: [
    ["/notes", (root) => root.append(h("h1", { tabindex: "-1" }, "Notes"), h("p", {}, "Made by the example")), "Notes"],
    ["/notes/broken", () => { throw new Error("broken on purpose"); }, "Broken"],
    ["/notes/leaves-badly", (root, page) => {
      root.append(h("h1", { tabindex: "-1" }, "Leaves badly"));
      page.onLeave(() => { throw new Error("broken on purpose"); });
    }, "Leaves badly"],
  ],
  liveLayer(page) {
    let calls = 0;
    page.onLeave(subscribe(() => {
      calls += 1;
      if (calls > 1) throw new Error("broken on purpose");
    }));
    const over = h("div", { class: "example-over" });
    const below = h("p", { class: "example-below" });
    const action = button("Example", () => below.classList.toggle("used"));
    return {
      over,
      below,
      action,
      show({ camera, picture }) {
        setText(over, picture ? camera.name : "");
        setText(below, `${camera?.name ?? "No camera"}, seen by the example`);
      },
    };
  },
});
