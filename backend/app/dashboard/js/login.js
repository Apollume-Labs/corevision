import { h, replace } from "./dom.js";
import { errorNote, field, form, loading } from "./widgets.js";

const LEAST = 15;
const MOST = 128;
const AGAIN = 3000;

export const passwordInput = (autocomplete) =>
  h("input", { type: "password", required: true, autocomplete, autocapitalize: "none", spellcheck: "false" });

// A new password, twice. `check` is for the form.
export function newPassword(name, label) {
  const first = passwordInput("new-password");
  const second = passwordInput("new-password");
  return {
    content: [
      field(name, label, first, `At least ${LEAST} characters. A few words that do not belong together are good.`),
      field("again", "The same again", second),
    ],
    value: () => first.value,
    check() {
      if (first.value && [...first.value].length < LEAST) return { [name]: `Use at least ${LEAST} characters.` };
      if ([...first.value].length > MOST) return { [name]: `Use at most ${MOST} characters.` };
      if (second.value && first.value !== second.value) return { again: "The two passwords are not the same." };
      return {};
    },
  };
}

// Shows what is needed until somebody is logged in, then calls `enter`.
export async function showLogin(main, enter, api, { wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms)) } = {}) {
  const show = (title, ...content) => {
    document.title = `${title} · CoreVision`;
    replace(main, h("div", { class: "login" }, h("h1", { tabindex: "-1" }, title), ...content));
    main.querySelector("input")?.focus();
  };
  show("CoreVision", loading("Loading"));
  let state = null;
  while (state === null) {
    try {
      ({ state } = await api.session());
    } catch (error) {
      show("CoreVision", errorNote(error), h("p", { class: "quiet" }, "Trying again by itself."));
      await wait(AGAIN);
    }
  }
  if (state === "logged_in") return enter();
  if (state === "setup_required") showSetup();
  else showForm();

  function showForm() {
    const name = nameInput();
    const password = passwordInput("current-password");
    show(
      "Log in",
      h("p", { class: "lead" }, "Your cameras and models stay on this computer."),
      form({
        content: [field("name", "Name", name), field("password", "Password", password)],
        submitLabel: "Log in",
        busyLabel: "Logging in",
        submit: () => api.logIn({ name: name.value.trim(), password: password.value }),
        done: enter,
      }),
      h(
        "details",
        {},
        h("summary", {}, "Password forgotten?"),
        h("p", {}, "On the computer that runs CoreVision, open a terminal in its folder and enter:"),
        h("p", { class: "code" }, "docker compose exec backend python -m app.reset_login"),
        h("p", {}, "It shows a code to make a new account. Cameras and scenarios stay as they are."),
      ),
    );
  }

  function showSetup() {
    const code = h("input", { type: "text", class: "code", required: true, maxlength: 100, autocomplete: "off", autocapitalize: "none", spellcheck: "false" });
    const name = nameInput();
    const password = newPassword("password", "Password");
    show(
      "Make your account",
      h("p", { class: "lead" }, "There is one account. It can see and change everything."),
      form({
        content: [
          field("code", "Setup code", code, "It is in the log of the backend: docker compose logs backend"),
          field("name", "Name", name),
          password.content,
        ],
        submitLabel: "Make account",
        busyLabel: "Making the account",
        check: password.check,
        submit: () => api.setUp({ code: code.value.trim(), name: name.value.trim(), password: password.value() }),
        done: enter,
      }),
    );
  }
}

const nameInput = () => h("input", { type: "text", required: true, maxlength: 100, autocomplete: "username", autocapitalize: "none", spellcheck: "false" });
