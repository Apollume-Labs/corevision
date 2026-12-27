# 0005. Extensions

Status: accepted, 2026-12-27.

## Context

Some features are developed outside this repository, for example the paid extension named in the
[roadmap](../ROADMAP.md). Nightglass must start, migrate and work fully without any extension. An extension
must not need changes to the files of Nightglass, and this repository must not name what a certain one does.

## Decision

An extension is a Python package that is installed in the same environment as the backend. It names one object
in the entry point group `nightglass.extensions`. What is installed is active. There is no upload, no
web address and no switch in the API: only the administrator who builds the image decides.

An extension runs inside the backend with all of its rights. This is an interface, not a sandbox.

### What an extension can do

It is a subclass of `Extension` in `app/extensions/__init__.py`, which holds the whole interface together with
`app/extensions/api.py`. All parts except the name and the versions are optional.

| Part | When it is used | Rules |
|---|---|---|
| `name`, `version`, `interface` | At the start | `interface` is the number of the interface that it was written for |
| `migrations` | `python -m app.migrate`, after those of the base | A folder with `versions` in it, and a version table of its own, `alembic_version_<name>` |
| `routers()` | At the start | Below `/api/v1/`. The first part after it must not be used by the base or another extension. The routes get the same checks as those of the base, and answer 503 while the extension is not active |
| `start(context)`, `stop()` | With the backend | In a thread. `context` has the database engine and the host names of the stack |
| `on_event(run_id, event)` | For each detection event of a current run | Called in the event loop, so it must only put the event aside |
| `before_delete(db, kind, id, name)` | Before a camera or pipeline is deleted | Can refuse with an error 409 that says why |
| `pipeline_changed(db, id, fields)` | In the transaction that changes a pipeline | Must not commit |
| `after_change()` | After a camera or pipeline was changed or deleted | To read again what it keeps in memory |
| `metrics(db)` | At `/metrics` | Names begin with `nightglass_<name>_` |
| `dashboard` | In the browser | A folder of files, served at `/extensions/<name>/` with the same headers as the dashboard |

An extension reads its own settings from environment variables that begin with its name.

### Database

- Tables of an extension begin with its name. It never changes a table of the base.
- Its foreign keys to tables of the base use `ON DELETE CASCADE`. So the base can delete a camera or pipeline
  when the extension is not installed any more. While it is installed, `before_delete` can refuse that first.
- The base never drops tables of an extension. Without the extension they stay and are not used.
- An extension that is installed but not active cannot refuse. So its rows for a camera go when that camera is
  deleted. While it is still starting, such a deletion answers 503 instead.

### Dashboard

`GET /api/v1/extensions` lists the name, version, state and script of each extension. The dashboard loads these scripts
with `import()`, which its Content Security Policy already allows, as they come from the same address.

The script is `extension.js`. Its default export is a function that gets what `js/extension-kit.js` exports and
returns any of: `navigation` (links), `routes` (pages), and `liveLayer` (something that is drawn over the picture on
the live page, and a part below it). When a script cannot be loaded, the dashboard works as without it and says so on the System page.

### When something is wrong

A broken extension never stops the base. It is not used, the log says why, and so do `GET /api/v1/extensions`,
the metric `nightglass_extension_active` and the System page. Texts of unknown errors are only in the log, as they
can hold passwords.

| What | Then |
|---|---|
| It cannot be loaded, has another interface or a name that is taken, or wants an address that is in use | It is not used |
| Its migration fails | All of it is undone, and the base is up to date. The backend sees that the tables are old and does not use it |
| The database does not answer yet | It is tried again every 5 s |
| `start` fails, or takes more than 60 s | It is not used |
| Error in `on_event`, `metrics`, `after_change` or `stop` | Logged at most once a minute for each part, counted in `nightglass_extension_errors_total`, and the base goes on |
| Error in `before_delete` or `pipeline_changed` | The change is not made, and the API answers 500. Otherwise data could go that the extension wanted to keep |
| Its script does not work | The dashboard works as without it |

### Image

An extension is a second image that begins with that of the backend and adds its package. A second Compose file
names this image for `backend` and `migrate`. The files of the base stay as they are.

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
