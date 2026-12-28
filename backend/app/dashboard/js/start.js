// The first script: asks who is there, and only then loads the rest.

import { api, onLoginNeeded } from "./api.js";
import { showLogin } from "./login.js";
import { createScene } from "./scene.js";

const main = document.getElementById("main");
const scene = createScene();
main.before(scene.element);

showLogin(main, async () => {
  // The login can end at any time, also from another computer. The address stays for the next one.
  onLoginNeeded(() => location.reload());
  scene.stop();
  document.body.classList.remove("closed");
  await import("./app.js");
}, api);
