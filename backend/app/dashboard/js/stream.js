// The event stream of one pipeline: a WebSocket that comes back by itself.

const DELAYS = [1000, 2000, 4000, 8000, 15000];
const STEADY = 10000; // a connection that lasted this long was a good one

// onState gets { state: "connecting" | "open" | "waiting" | "refused" | "closed", retryAt, reason }
export function openStream(
  url,
  { onEvent, onState, onNewRun = () => {} },
  { Socket = globalThis.WebSocket, setTimer = setTimeout, clearTimer = clearTimeout, now = Date.now, random = Math.random } = {},
) {
  let socket = null;
  let timer = null;
  let failures = 0;
  let closed = false;
  let newRunAt = -Infinity;

  const report = (state, extra = {}) => onState({ state, retryAt: null, reason: null, ...extra });

  function connect() {
    timer = null;
    report("connecting");
    let openedAt = null;
    let mine;
    try {
      mine = new Socket(url);
    } catch {
      retry();
      return;
    }
    socket = mine;
    mine.onopen = () => {
      if (mine !== socket) return;
      openedAt = now();
      report("open");
    };
    mine.onmessage = ({ data }) => {
      if (mine !== socket) return;
      let message;
      try {
        message = JSON.parse(data);
      } catch {
        return;
      }
      onEvent(message);
    };
    mine.onclose = ({ code, reason }) => {
      if (mine !== socket) return;
      socket = null;
      // 1008 and 4404: asking again cannot help.
      if (code === 1008 || code === 4404) {
        closed = true;
        report("refused", { reason: reason || "The server refused the connection." });
        return;
      }
      // The pipeline begins a new run. Not twice in a second, whatever the server does.
      if (code === 4001) {
        onNewRun();
        failures = 0;
        const again = now() - newRunAt < 1000;
        newRunAt = now();
        if (!again) {
          connect();
          return;
        }
      }
      if (openedAt !== null && now() - openedAt >= STEADY) failures = 0;
      retry();
    };
  }

  function retry() {
    const base = DELAYS[Math.min(failures, DELAYS.length - 1)];
    const delay = Math.round(base * (1 + 0.2 * random())); // not all pages at the same moment
    failures += 1;
    report("waiting", { retryAt: now() + delay });
    timer = setTimer(connect, delay);
  }

  connect();
  return {
    // The server answers again: do not wait any longer.
    now() {
      if (closed || timer === null) return;
      clearTimer(timer);
      failures = 0;
      connect();
    },
    close() {
      if (closed) return;
      closed = true;
      clearTimer(timer);
      const old = socket;
      socket = null;
      old?.close();
      report("closed");
    },
  };
}

export function streamUrl(id, location = globalThis.location) {
  return `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws/pipelines/${id}/events`;
}
