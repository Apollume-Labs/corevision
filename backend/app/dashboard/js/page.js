import { tell } from "./tell.js";

// What a view gets: it ends with the page. `navigate` changes the address.
export function createPage({ poll, navigate, ...rest }) {
  const life = new AbortController();
  const polls = [];
  const cleanups = [];
  const page = {
    ...rest,
    signal: life.signal,
    poll(task, pause) {
      const p = poll(task, pause);
      polls.push(p);
      return p;
    },
    onLeave: (cleanup) => cleanups.push(cleanup),
    // For the end of something slow: does nothing when the user has gone elsewhere meanwhile.
    go(address) {
      if (!life.signal.aborted) navigate(address);
    },
  };
  return {
    page,
    refresh: () => polls.forEach((p) => p.now()),
    leave() {
      life.abort();
      polls.forEach((p) => p.stop());
      tell(cleanups);
    },
  };
}
