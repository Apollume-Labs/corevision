# Dashboard

The web page at `/`. Static HTML, CSS and JavaScript modules in `backend/app/dashboard`, with no
framework, no build step and nothing loaded from other sites. The backend serves the files with a
strict content security policy (`backend/app/api/dashboard.py`).

## Where things are

| File in `js/` | What it does |
|---|---|
| `app.js` | Addresses (`#/cameras`), health, the notice when the backend is gone |
| `api.js`, `errors.js` | Requests, and API errors in plain words |
| `status.js` | What each state means and which actions it allows |
| `views/` | One file per page |
| `pipeline-form.js`, `pipeline-actions.js` | Shared by the list and the page of a pipeline |
| `preview.js`, `player.js` | What the picture area shows, and WebRTC with HLS as fallback |
| `stream.js`, `sightings.js` | The event WebSocket, and events turned into a short list |
| `dom.js`, `widgets.js`, `poll.js`, `format.js` | Small helpers |

## Rules

- Build elements with `h()`. Text from the API must stay text: a test refuses `innerHTML` and similar.
- No inline script or style, and no address of another site.
- A picture is only shown while new frames arrive. After 3 s without one, it is covered.
- Do not ask `/models` or `/health/ready` often: without Triton they take seconds. Use `poll()`, which
  waits for the answer first and rests while the page is hidden.

## Behaviour worth knowing

- The detection list shows objects, not events: one line per tracked object. Without tracking, one
  line per class and camera until it has been gone for 2 s. The newest 200 lines are kept, in the
  page only.
- A camera's part of the picture is covered when its status is offline, or when its events stop for
  4 s while the event connection is open.
- After 30 s in the background, the page closes its video and events. It opens them again when shown.
- HLS needs a browser that plays it without help. In others, only WebRTC works.

## Work on it without Docker

A mock server keeps made-up cameras in memory and uses the real request and answer schemas. In
`backend`, with the development dependencies installed:

```
python -m tests.dashboard.mock_server --clips FOLDER
```

Open <http://127.0.0.1:8700/>. For a moving preview, put `one.mp4` and `four.mp4` in the folder and keep
<http://127.0.0.1:8701/publisher.html> open in a second tab. To see failures, switch parts off:

```
curl --json '{"triton": false}' http://127.0.0.1:8700/_mock
```

The start of `backend/tests/dashboard/mock_server.py` lists what it understands. It does not replace a
test with the real runtime.

## Tests

`pytest tests/dashboard` checks the files, the routes they use and the mock server. The JavaScript tests
run with Node 20 or later, or without Node at
<http://127.0.0.1:8700/_repo/tests/dashboard/run.html>:

```
node --test backend/tests/dashboard/*.test.js
```
