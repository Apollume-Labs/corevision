// The first script: asks who is there, and only then loads the rest.

import { api, onLoginNeeded } from "./api.js";
import { showLogin } from "./login.js";

const main = document.getElementById("main");

showLogin(main, async () => {
  // The login can end at any time, also from another computer. The address stays for the next one.
  onLoginNeeded(() => location.reload());
  document.body.classList.remove("closed");
  await import("./app.js");
}, api);
