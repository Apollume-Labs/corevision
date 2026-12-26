// Run a task again and again. The pause starts when the task has ended, so slow answers never pile
// up, and nothing is asked while the page is hidden.

export function poll(task, pause, { doc = document, setTimer = setTimeout, clearTimer = clearTimeout } = {}) {
  let timer = null;
  let running = false;
  let again = false;
  let stopped = false;

  async function run() {
    clearTimer(timer);
    timer = null;
    if (stopped) return;
    if (running) {
      again = true;
      return;
    }
    running = true;
    try {
      await task();
    } catch {
      // The task shows its own errors. Polling goes on.
    }
    running = false;
    if (stopped) return;
    if (again) {
      again = false;
      run();
    } else if (!doc.hidden) timer = setTimer(run, typeof pause === "function" ? pause() : pause);
  }

  function onVisibility() {
    if (doc.hidden) {
      clearTimer(timer);
      timer = null;
    } else run();
  }

  doc.addEventListener("visibilitychange", onVisibility);
  run();
  return {
    now: run,
    stop() {
      stopped = true;
      clearTimer(timer);
      doc.removeEventListener("visibilitychange", onVisibility);
    },
  };
}
