import { api } from "../api.js";
import { h, memo } from "../dom.js";
import { moment } from "../format.js";
import { icon } from "../icons.js";
import { chooseLook, chosenLook, LOOKS, onLook } from "../look.js";
import { newPassword, passwordInput } from "../login.js";
import { announce, bar, button, confirmDialog, empty, errorNote, field, formDialog, loading, noteDialog, segments } from "../widgets.js";

const SCOPES = { read: "Can only look", control: "Can also change, start and stop" };

export default function account(root, page) {
  const who = h("p", { class: "quiet" });
  const list = h("div", {}, loading("Loading tokens"));
  const draw = memo(list);
  const look = h("div", {});
  const drawLook = memo(look);
  root.append(
    bar(h("h1", { tabindex: "-1" }, "Account"), who, button("Log out", () => leave(false), { "data-key": "out" })),
    h(
      "div",
      { class: "account" },
      h(
        "section",
        {},
        h("div", { class: "section-head" }, h("h2", { tabindex: "-1" }, "Tokens for your programs"), button([icon("plus", 16, 2.2), "Add token"], add, { kind: "primary", "data-key": "add" })),
        h("p", { class: "quiet" }, "Each program gets its own, so that you can take it away again. Prometheus needs one too."),
        list,
      ),
      h(
        "section",
        {},
        h("h2", {}, "Your login"),
        h("p", { class: "quiet" }, "There is one account. Everybody with its password can see and change everything."),
        h("div", { class: "actions" }, button("Change password", changePassword, { "data-key": "password" }), button("Log out everywhere", () => leave(true), { "data-key": "everywhere" })),
        h("h2", {}, "Look"),
        look,
      ),
    ),
  );
  const looks = () => drawLook(chosenLook(), () => segments("Look", LOOKS, chosenLook(), (name) => chooseLook(name), "look"));
  looks();
  page.onLeave(onLook(looks));
  api.session(page.signal).then(({ name }) => {
    who.textContent = name ? `You are logged in as ${name}.` : "";
  }, () => {});

  const reading = page.poll(async () => {
    try {
      const tokens = await api.tokens(page.signal);
      draw(tokens, () =>
        tokens.length === 0 ? empty("No tokens", "The dashboard needs none.") : h("ul", { class: "rows" }, tokens.map(row)),
      );
    } catch (error) {
      if (!page.signal.aborted) draw(["error", error.message], () => errorNote(error));
    }
  }, 15000);

  const row = (token) =>
    h(
      "li",
      { class: "row" },
      h(
        "div",
        { class: "row-main" },
        h("h3", {}, token.name),
        h("p", { class: "quiet" }, token.last_used_at ? `Last used: ${moment(token.last_used_at)}` : "Never used"),
        token.expires_at && h("p", { class: "quiet" }, `${new Date(token.expires_at) > new Date() ? "Ends" : "Ended"}: ${moment(token.expires_at)}`),
      ),
      h("p", {}, SCOPES[token.scope]),
      h("div", { class: "actions" }, button("Remove", () => remove(token), { "data-key": `t:${token.id}:remove`, "aria-label": `Remove ${token.name}` })),
    );

  function remove(token) {
    confirmDialog({
      title: `Remove ${token.name}?`,
      text: "The program that uses this token is locked out at once.",
      label: "Remove token",
      busyLabel: "Removing",
      async action() {
        await api.removeToken(token.id);
        reading.now();
        announce(`${token.name} is removed`);
      },
    });
  }

  function add() {
    const name = h("input", { type: "text", required: true, maxlength: 100, autocomplete: "off" });
    const scope = h("select", {}, Object.entries(SCOPES).map(([value, label]) => h("option", { value }, label)));
    const days = h("input", { type: "number", min: 1, max: 3650, step: 1, inputmode: "numeric" });
    let made = null;
    formDialog({
      title: "Add token",
      content: [
        field("name", "Name", name, "The program that will use it."),
        field("scope", "What it can do", scope),
        field("days", "Days until it ends", days, "Leave it empty for a token without an end."),
      ],
      submitLabel: "Add token",
      busyLabel: "Adding",
      async submit() {
        made = await api.addToken({ name: name.value.trim(), scope: scope.value, days: days.value.trim() ? Number(days.value) : null });
        reading.now();
      },
      done: () => showToken(made),
    });
  }

  function showToken({ name, token }) {
    const value = h("input", { type: "text", class: "code", readonly: true, value: token, "aria-label": "Token", onFocus: () => value.select() });
    noteDialog({
      title: `The token for ${name}`,
      content: [
        h("p", { class: "intro" }, "Copy it now. It cannot be shown again."),
        h("div", { class: "field" }, value),
        h("p", { class: "hint" }, "The program sends it with each request as: Authorization: Bearer, a space, and the token."),
      ],
    });
  }

  function changePassword() {
    const old = passwordInput("current-password");
    const password = newPassword("new_password", "New password");
    formDialog({
      title: "Change password",
      intro: "All other browsers are logged out. API tokens go on working.",
      content: [field("old_password", "Password of now", old), password.content],
      submitLabel: "Change password",
      busyLabel: "Changing",
      check: password.check,
      async submit() {
        await api.changePassword({ old_password: old.value, new_password: password.value() });
        announce("The password is changed");
      },
    });
  }

  function leave(everywhere) {
    confirmDialog({
      title: everywhere ? "Log out everywhere?" : "Log out?",
      text: everywhere ? "All browsers have to log in again. API tokens go on working." : "Scenarios go on without you.",
      label: "Log out",
      busyLabel: "Logging out",
      async action() {
        await api.logOut(everywhere);
        location.reload();
      },
    });
  }
}
