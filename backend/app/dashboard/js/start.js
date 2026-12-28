// The first script: asks who is there, and only then loads the rest.

import { api, onLoginNeeded } from "./api.js";
import { h } from "./dom.js";
import { corners, icon, logo } from "./icons.js";
import { showLogin } from "./login.js";
import { applyLook } from "./look.js";

applyLook();
for (const element of document.querySelectorAll("[data-icon]")) element.prepend(icon(element.dataset.icon));
document.querySelector(".wordmark").prepend(logo(24));

// Objects in the picture beside the login, as parts of its width and height.
const MARKED = [
  [0.476, 0.66, 0.614, 0.845], [0.796, 0.507, 0.904, 0.612], [0.436, 0.542, 0.527, 0.647], [0.638, 0.391, 0.742, 0.513],
  [0.374, 0.483, 0.46, 0.538], [0.782, 0.352, 0.849, 0.419], [0.334, 0.376, 0.406, 0.477], [0.565, 0.354, 0.625, 0.438],
];
const main = document.getElementById("main");
const scene = h("div", { class: "login-picture", "aria-hidden": "true" }, h("img", { src: "img/hall.jpg", alt: "" }), corners(MARKED));
document.body.prepend(scene);

showLogin(main, async () => {
  // The login can end at any time, also from another computer. The address stays for the next one.
  onLoginNeeded(() => location.reload());
  scene.remove();
  document.body.classList.remove("closed");
  await import("./app.js");
}, api);
