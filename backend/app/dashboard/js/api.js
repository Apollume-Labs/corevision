import { ApiError, networkError } from "./errors.js";

const PREFIX = "/api/v1";
const PAGE = 500;

// Tells the page whether the API answers at all. Any answer counts, also an error.
const reach = { ok: null, since: null, listeners: new Set() };

function setReach(ok) {
  if (ok) reach.since = Date.now();
  if (reach.ok === ok) return;
  reach.ok = ok;
  for (const listener of reach.listeners) listener(ok, reach.since);
}

export function onReach(listener) {
  reach.listeners.add(listener);
  return () => reach.listeners.delete(listener);
}

// A new login is needed: the one before has ended.
const LOGIN = new Set(["login_required", "setup_required"]);
let loginNeeded = () => {};
export const onLoginNeeded = (listener) => {
  loginNeeded = listener;
};

export const lastAnswerAt = () => reach.since;

export async function request(method, path, { body, signal, timeout = 40000 } = {}) {
  const limit = AbortSignal.timeout(timeout);
  let response;
  let data = null;
  try {
    response = await fetch(path, {
      method,
      headers: body === undefined ? {} : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: signal ? AbortSignal.any([signal, limit]) : limit,
      cache: "no-store",
    });
    const text = await response.text();
    try {
      data = text ? JSON.parse(text) : null;
    } catch {
      data = null;
    }
  } catch (error) {
    if (signal?.aborted) throw error; // the page was left
    setReach(false);
    throw networkError();
  }
  // A proxy in front of a stopped API answers with an error page that is not JSON.
  if (!response.ok && !data?.error && response.status >= 502) {
    setReach(false);
    throw networkError();
  }
  setReach(true);
  if (response.ok) return data;
  const error = data?.error;
  if (response.status === 401 && LOGIN.has(error?.code)) loginNeeded();
  throw new ApiError(
    response.status,
    error?.code ?? "unknown",
    error?.message ?? `CoreVision answered with error ${response.status}.`,
    error?.details,
  );
}

async function all(path, signal, timeout) {
  const items = [];
  for (;;) {
    const page = await request("GET", `${PREFIX}${path}?limit=${PAGE}&offset=${items.length}`, { signal, timeout });
    items.push(...page);
    if (page.length < PAGE) return items;
  }
}

const call = (method, path, body, options) => request(method, PREFIX + path, { body, ...options });

export const api = {
  session: (signal) => call("GET", "/session", undefined, { signal, timeout: 10000 }),
  setUp: (data) => call("POST", "/setup", data),
  logIn: (data) => call("POST", "/session", data),
  logOut: (everywhere) => request("DELETE", `${PREFIX}/session?everywhere=${everywhere}`),
  changePassword: (data) => call("PUT", "/account/password", data),
  tokens: (signal) => call("GET", "/tokens", undefined, { signal }),
  addToken: (data) => call("POST", "/tokens", data),
  removeToken: (id) => call("DELETE", `/tokens/${id}`),

  ready: (signal) => request("GET", "/health/ready", { signal, timeout: 15000 }),
  extensions: (signal) => call("GET", "/extensions", undefined, { signal }),

  cameras: (signal) => all("/cameras", signal, 10000),
  createCamera: (data) => call("POST", "/cameras", data),
  updateCamera: (id, data) => call("PATCH", `/cameras/${id}`, data),
  checkCamera: (id) => call("POST", `/cameras/${id}/check`),
  deleteCamera: (id) => call("DELETE", `/cameras/${id}`),

  models: (signal) => all("/models", signal),
  tritonModels: (signal) => call("GET", "/models/triton", undefined, { signal }),
  checkModel: (data, signal) => call("POST", "/models/check", data, { signal }),
  createModel: (data) => call("POST", "/models", data),
  deleteModel: (id) => call("DELETE", `/models/${id}`),

  pipelines: (signal) => all("/pipelines", signal, 10000),
  pipeline: (id, signal) => call("GET", `/pipelines/${id}`, undefined, { signal }),
  createPipeline: (data) => call("POST", "/pipelines", data),
  updatePipeline: (id, data) => call("PATCH", `/pipelines/${id}`, data),
  deletePipeline: (id) => call("DELETE", `/pipelines/${id}`),
  startPipeline: (id) => call("POST", `/pipelines/${id}/start`),
  stopPipeline: (id) => call("POST", `/pipelines/${id}/stop`),
  restartPipeline: (id) => call("POST", `/pipelines/${id}/restart`),
  // { min_score }, { follow: { camera_id, track_id } } or { follow: null }: what is left out stays as it is.
  setDisplay: (id, display) => call("PUT", `/pipelines/${id}/display`, display),
  metrics: (id, signal) => call("GET", `/pipelines/${id}/metrics`, undefined, { signal, timeout: 10000 }),
};
