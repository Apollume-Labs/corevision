// The parts of the dashboard that installed extensions bring, see docs/adr/0005-extensions.md. One that is
// broken is named on the System page, and everything else works as without it.
//
// `list` asks the API, `load` gets a script, `kit` is what the scripts may use.
export function createExtensions({ list, load, kit }) {
  const listeners = new Set();
  const parts = new Map(); // by name: { part } or { problem }
  let found = null; // null: not known yet

  const tell = () => listeners.forEach((listener) => listener());
  const working = () => [...parts.values()].flatMap(({ part }) => part ?? []);

  async function add({ name, script }) {
    try {
      const { default: create } = await load(script);
      parts.set(name, { part: check(create(kit)) });
    } catch (error) {
      console.error(`Extension ${name}`, error);
      parts.set(name, { problem: "Its pages could not be loaded." });
    }
  }

  return {
    async read() {
      const answer = await list();
      await Promise.all(answer.filter((each) => each.script && !parts.get(each.name)?.part).map(add));
      found = answer;
      tell();
    },
    // True while a page that is not known could still come.
    waits: () => found === null || found.some((each) => each.state === "starting"),
    routes: () => working().flatMap((part) => part.routes),
    navigation: () => working().flatMap((part) => part.navigation),
    // Starts of new layers for a live page, those that were not in `known`.
    liveLayers: (known = new Set()) => working().filter((part) => part.liveLayer && !known.has(part)),
    // For the System page.
    items: () =>
      (found ?? []).map(({ name, state, problem }) => {
        const title = `Extension: ${name}`;
        const broken = parts.get(name)?.problem;
        if (state === "failed") return { name: title, tone: "bad", label: "Not used", note: problem };
        if (state === "starting") return { name: title, tone: "busy", label: "Starting", note: null };
        if (broken) return { name: title, tone: "bad", label: "Pages missing", note: broken };
        return { name: title, tone: "ok", label: "Working", note: null };
      }),
    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
  };
}

function check({ navigation = [], routes = [], liveLayer = null }) {
  const isText = (value) => typeof value === "string" && value !== "";
  const links = navigation.every(({ label, address }) => isText(label) && isText(address) && address.startsWith("/"));
  const pages = routes.every(([pattern, view, title]) => isText(pattern) && new RegExp(`^${pattern}$`) && typeof view === "function" && isText(title));
  if (!links || !pages || (liveLayer !== null && typeof liveLayer !== "function")) throw new TypeError("not the parts that were agreed");
  return { navigation, routes, liveLayer };
}
