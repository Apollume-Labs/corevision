// Just enough of node:test and node:assert to run the same tests in a browser, see run.html.
const tests = [];
// What goes wrong outside of a test, for example in a timer, fails the run as well.
const strays = [];
// Errors that the page only writes down (tell.js). A test that expects some replaces this.
const write = console.error;
console.error = (...what) => {
  strays.push(what.map((each) => String(each?.stack ?? each)).join(" "));
  write.apply(console, what);
};
addEventListener("error", (event) => strays.push(event.message));
addEventListener("unhandledrejection", (event) => strays.push(String(event.reason?.stack ?? event.reason)));
export const test = (name, run) => tests.push([name, run]);

const fail = (message, a, b) => {
  throw new Error(`${message ?? "Not equal"}: ${JSON.stringify(a)} and ${JSON.stringify(b)}`);
};
const plain = (value) =>
  value && typeof value === "object" && !Array.isArray(value)
    ? Object.fromEntries(Object.keys(value).sort().map((key) => [key, plain(value[key])]))
    : Array.isArray(value)
      ? value.map(plain)
      : value;

export default {
  ok: (value, message) => value || fail(message, value, true),
  equal: (a, b, message) => Object.is(a, b) || fail(message, a, b),
  deepEqual: (a, b, message) => JSON.stringify(plain(a)) === JSON.stringify(plain(b)) || fail(message, a, b),
  match: (text, pattern) => pattern.test(text) || fail("No match", text, String(pattern)),
};

export async function report() {
  const lines = [];
  let failed = 0;
  for (const [name, run] of tests) {
    const before = strays.length;
    try {
      await run();
      lines.push(`ok      ${name}`);
    } catch (error) {
      failed += 1;
      lines.push(`FAILED  ${name}\n        ${error.message}`);
    }
    for (const stray of strays.slice(before)) lines.push(`FAILED  outside, during: ${name}\n        ${stray}`);
  }
  await new Promise((resolve) => setTimeout(resolve, 100)); // rejections are told a little later
  const summary = `${tests.length - failed} passed, ${failed + strays.length} failed`;
  document.title = summary;
  document.getElementById("report").textContent = [summary, ...lines].join("\n");
}
