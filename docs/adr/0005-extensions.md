# 0005. Extensions

Status: accepted, 2026-12-27.

## Context

Some features are developed outside this repository, for example the paid extension named in the
[roadmap](../ROADMAP.md). CoreVision must start, migrate and work fully without any extension. An extension
must not need changes to the files of CoreVision, and this repository must not name what a certain one does.

## Decision

An extension is a Python package that is installed in the same environment as the backend. It names one object
in the entry point group `corevision.extensions`. What is installed is active. There is no upload, no
web address and no switch in the API: only the administrator who builds the image decides.

An extension runs inside the backend with all of its rights. This is an interface, not a sandbox.

### What an extension can do

It is a subclass of `Extension` in `app/extensions/__init__.py`, which holds the whole interface together with
`app/extensions/api.py`. The second one names what else of CoreVision an extension may import: the tables of cameras and pipelines,
errors, common types of the API, the lock for changes, and the look-up of names that keeps the services of the stack
out of reach. All parts except the name and the versions are optional.

| Part | When it is used | Rules |
|---|---|---|
| `name`, `version`, `interface` | At the start | `interface` is the number of the interface that it was written for |
| `migrations` | `python -m app.migrate`, after those of the base | A folder with `versions` in it, and a version table of its own, `alembic_version_<name>` |
| `routers()` | At the start | Below `/api/v1/`. The first part after it must not be used by the base or another extension. The routes get the same checks as those of the base, and answer 503 while the extension is not active |
| `start(context)`, `stop()` | With the backend | In a thread, with 60 s and 8 s. `context` has the database engine and the host names of the stack. When `start` ends too late, `stop` is called |
| `on_event(run_id, event)` | For each detection event of a current run | Called in the event loop, so it must only put the event aside. What waits here holds up the whole backend |
| `before_delete(db, kind, id, name)` | Before a camera or pipeline is deleted | Can refuse with an error 409 that says why. Must not commit or wait, as no other change can be made meanwhile. Also asked when its `start` failed, so it may only use `db` |
| `pipeline_changed(db, id, fields)` | In the transaction that changes a pipeline | Must not commit or wait |
| `after_change()` | After a camera or pipeline was changed or deleted, and once after the start | To read again what it keeps in memory |
| `metrics(db)` | At `/metrics` | In a thread, with 2 s. Names begin with `corevision_<name>_` |
| `dashboard` | In the browser | A folder of files, served at `/extensions/<name>/` with the same headers as the dashboard |

An extension reads its own settings from environment variables that begin with its name.

### Database

- Tables of an extension begin with its name. It never changes a table of the base.
- Its foreign keys to tables of the base use `ON DELETE CASCADE`. So the base can delete a camera or pipeline
  when the extension is not installed any more. While it is installed, `before_delete` can refuse that first.
- The base never drops tables of an extension. Without the extension they stay and are not used.
- An extension whose `start` failed, for example because of a wrong setting, is still asked, and can refuse. Only
  `Conflict` counts then, and a fault of the database stops the deletion as always. Its other errors, also `Unavailable`, are
  only logged, as they could last for ever. One that could not be loaded, whose routes were refused, or whose tables are not up
  to date cannot refuse, so its rows for a camera go when that camera is deleted.
- A migration of the base changes `cameras` and `pipelines` in place. It never drops and rebuilds them, as tables of
  extensions refer to them, also of ones that were removed.
- While an extension is still starting, a deletion, or a change of a pipeline, answers 503 instead.
- `alembic check` and `alembic revision --autogenerate` leave out the tables of extensions.

### Dashboard

`GET /api/v1/extensions` lists the name, version, state and script of each extension. The dashboard loads these scripts
with `import()`, which its Content Security Policy already allows, as they come from the same address.

The script is `extension.js`. Its default export is a function that gets what `js/extension-kit.js` exports and
returns any of: `navigation` (links), `routes` (pages), and `liveLayer` (something that is drawn over the picture on
the live page, a part below it, and a button beside "Full screen"). The kit also has the live picture, forms and the words for API errors.
An error of the API can name pages that are in the way in `details.links`, as `{"name": "Front door", "address": "/notes/3"}`: the
dashboard then shows links to them, also on its own pages when an extension refuses a deletion. When a script cannot be loaded, or not within 10 s, the dashboard works as without it and says so on the System page.
Errors in its pages, its layer and its listeners stay in the console of the browser.

### When something is wrong

An extension that is damaged, too old, or fails does not stop the base. It is not used, the log says why, and so do `GET /api/v1/extensions`,
the metric `corevision_extension_active` and the System page. Texts of unknown errors are only in the log, as they
can hold passwords.

| What | Then |
|---|---|
| It cannot be loaded, has another interface or a name that is taken, or wants an address that is in use | It is not used |
| Loading it or asking for its routes takes more than 20 s each | It is not used |
| A route cannot be described in the API reference, or a router wants to run something at the start | It is not used |
| The list in its package is damaged | It is named by its package, and the others are used |
| Its migration fails, or takes more than 10 minutes | All of it is undone, and the base is up to date. The backend sees that the tables are old and does not use it. After one that took too long, the tables of the extensions behind it are left as they are too, until the next start |
| The database does not answer yet | It is tried again every 5 s |
| The database answers, but `start` still reports that one does not | It is not used after 3 tries |
| `start` fails, or takes more than 60 s | It is not used |
| Error in `on_event`, `metrics`, `after_change` or `stop` | Logged at most once a minute for each part, counted in `corevision_extension_errors_total`, and the base goes on |
| Error in `before_delete` or `pipeline_changed` | The change is not made, and the API answers 500. Otherwise data could go that the extension wanted to keep |
| Its script does not work | The dashboard works as without it |

### Image

An extension is a second image that begins with that of the backend and adds its package. A second Compose file
names this image for `backend` and `migrate`. The files of the base stay as they are.

### What it can still do

These limits are accepted, because only the administrator installs extensions, and they run with all rights:

- One that waits in `on_event` holds up the backend, and one that waits in `before_delete` or
  `pipeline_changed` holds up all changes. A time limit is not possible there: the first runs in the event loop, and the
  others share the transaction of the change. One that waits in `after_change` holds up the request that made the change.
- It can use up memory, or end the process on purpose.
- A script without end stops the dashboard in that browser.
- When a data model of its routes has the name of one of the base, the API reference shows both with longer names. So its
  models should begin with its name.

## How it is tested

`backend/tests/example_extension` is a small extension that uses each part once: a table, a route, a refused
deletion, a metric, a page. The tests run the base without it, with it, after it was removed with its data still
in the database, and with ones that fail in each part.

## Consequences

- The interface is a promise. A change that breaks it raises `interface`.
- Modules that are not named here can change at any time.
- A later login protects the routes and files of extensions in the same way as those of the base.

## Alternatives not taken

| Alternative | Why not |
|---|---|
| A separate service that listens to `/ws/events` | Cleaner borders, but it would need its own access to the base, its own login and page, and it could lose events while it is not connected. It remains possible |
| A long-lived fork | Every fix would have to be merged by hand, and code could get into the wrong repository |
| Extensions chosen in the API | Loading code through an API without a login is a risk |
| One chain of migrations | The base could not migrate without the files of the extension |
