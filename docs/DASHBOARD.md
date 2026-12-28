# Dashboard

The web page at `/`. Static HTML, CSS and JavaScript modules in `backend/app/dashboard`, with no
framework, no build step and nothing loaded from other sites. The backend serves the files with a
strict content security policy (`backend/app/api/dashboard.py`).

## Where things are

| File in `js/` | What it does |
|---|---|
| `start.js`, `login.js` | Who is there: the login page, and the first account. Only then the rest is loaded |
| `app.js`, `page.js` | Addresses (`#/cameras`), health, the notice when the backend is gone, and what ends with a page |
| `api.js`, `errors.js` | Requests, and API errors in plain words |
| `lists.js`, `store.js` | The cameras, pipelines and models that all pages share |
| `status.js`, `camera-now.js`, `measures.js` | What states and measurements mean, and which actions a state allows |
| `views/` | One file per page |
| `pipeline-form.js`, `pipeline-actions.js` | Shared by the pages that show pipelines |
| `first-steps.js` | What comes after the first camera and the first model |
| `picture.js`, `player.js`, `preview.js` | The live picture: one connection per pipeline, WebRTC with HLS as fallback, and where each camera is in it |
| `feed.js`, `stream.js`, `runs.js`, `silence.js`, `sightings.js` | The event WebSockets, and events turned into a short list of what was seen |
| `dom.js`, `widgets.js`, `poll.js`, `format.js` | Small helpers |

`scene.js` draws the harbour that is shown while nobody is logged in, or while nothing runs.

`fonts/` holds Unbounded for names and titles, and Hanken Grotesk for everything else, both under the SIL
Open Font License 1.1: latin and latin-ext, as WOFF2.

## How it looks

A night glass is the telescope of a watch at sea: the dark harbour gets bright inside the round lens. So
the page is night blue, and what matters is round and lit: the state of a thing is a ring, the parts of
the system are lenses, and "Just seen" is a log with one ring for each sighting.

- Ultramarine (`--sea`) is the frame: the navigation, the login, and what deserves a look.
- The picture is as large as it can be and goes to the edges. Nothing lies on it except the boxes.
- On a phone the pages for every day are at the bottom, where the thumb is, and the setup is at the top.
- The lens follows the pointer. With reduced motion it stands still.

## Rules

- Build elements with `h()`. Text from the API must stay text: a test refuses `innerHTML` and similar.
- No inline script or style, and no address of another site.
- A picture is only shown while new frames arrive. After 3 s without one, it is covered.
- Coral (`--accent`) is for the chosen camera and the main button, and never means a problem. Problems
  and deleting are yellow (`--problem`), and always have words too.
- While the API or its database does not answer, states are "Unknown" and measurements are dashes. The
  last lists stay on the page, with a notice that they may be old, and a running picture goes on.
- Say what happened and what to do next, in plain words (`errors.js`). The original of a failure stays
  one click away under "Details", so that it can be reported.
- What can be clicked is at least 44 px high. A control that cannot be used now gets `aria-disabled` and
  stays, so that the keyboard focus is not lost.
- Do not ask `/models` or `/health/ready` often: without Triton they take seconds. Use `poll()`, which
  waits for the answer first and rests while the page is hidden.

## Behaviour worth knowing

- A pipeline with several cameras is one video with a grid. The large view is that video, cut to one
  camera. The small views are drawn from the same video, 8 times a second.
- The boxes are part of the video. The slider asks the API to draw fewer of them, which changes the
  picture for everyone who watches. It filters "Just seen" in the page, and not the events page. It cannot
  go below the threshold of the pipeline, because nothing below it is reported.
- No label covers another one, so in a crowded picture some boxes have no name. The object with the highest
  score always has its label. An object without one still counts and is in the events.
- "Just seen" and the events page show objects, not events: one line per tracked object. Without
  tracking, one line per class and camera until it has been gone for 2 s. They start when the page is
  opened, and keep 200 lines for each pipeline.
- Track numbers start again with every run, so the page keeps runs apart. It notices a new run by the
  state of the pipeline, or when the event connection is closed with code 4001.
- Start and Stop take turns in the same place. After an answer the button rests for 1 s, so that a double
  click does not undo itself.
- A camera's picture is covered when its status is offline, or when its events stop while the event
  connection is open: for 4 s, or longer when the pipeline skips frames (`silence.js`).
- In the first 10 s of a run, "no video received" is shown as "Connecting". Any other reason is shown at
  once (`camera-now.js`).
- Only a running pipeline keeps the state of its cameras up to date. For all others the page says that it
  is the state of the last check, and how long ago that was.
- When the login ends, also from another browser, the page loads itself again and shows the login page. The
  address stays, so after the login the same page opens.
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

In Windows PowerShell use Git Bash for this command.

The start of `backend/tests/dashboard/mock_server.py` lists what it understands. It does not replace a
test with the real runtime.

## Tests

`pytest tests/dashboard` checks the files, the routes they use and the mock server. The JavaScript tests
run with Node 24:

```
node --test backend/tests/dashboard/*.test.js
```

<http://127.0.0.1:8700/_repo/tests/dashboard/run.html> runs them in a browser, and also three files that
need a real page: `elements.browser.js`, `login.browser.js`, and `app.browser.js`, which runs the whole app with a made-up API,
events and video. Any static file server does too. In `backend`:

```
python -m http.server 8123 --bind 127.0.0.1
```

Then a Chromium browser on the same computer prints the result, and does not really wait for the timers:

```
chrome --headless --virtual-time-budget=300000 --dump-dom http://127.0.0.1:8123/tests/dashboard/run.html
```
