# 0005. Extensions

Status: proposed, 2026-12-27. Nothing of this is built yet.

## Context

Some features are developed outside this repository, for example the paid extension named in the
[roadmap](../ROADMAP.md). Nightglass must start, migrate and work fully without any extension. An extension
must not need changes to the files of Nightglass, and this repository must not name what a certain one does.

## Decision

An extension is a Python package that is installed in the same environment as the backend. It names one object
in the entry point group `nightglass.extensions`. What is installed is active. There is no upload and no
switch in the API: only who builds the image decides.

An extension runs inside the backend with all of its rights. This is an interface, not a sandbox.

### What an extension can do

`app/extensions.py` holds the whole interface. All parts except the name and the versions are optional.

| Part | When it is used | Rules |
|---|---|---|
| `name`, `version`, `interface` | At the start | `interface` is a number. Another one than that of the backend stops the start, with a message that names both |
| `migrations` | `python -m app.migrate`, after those of the base | Its own folder and its own version table, `alembic_version_<name>` |
| `routers` | At the start | Below `/api/v1/`. A path that exists already stops the start. They get the same checks of origin and access as the base |
| `start(context)`, `stop()` | With the backend | `context` has the settings, the database engine, the names of classes, and the hosts of the stack |
| `on_events(run_id, events)` | For each detection event of the current run | Called in the event loop, so it must only put them aside. An error is logged and counted, and the base goes on |
| `before_delete(db, kind, id)` | Before a camera or pipeline is deleted | Can refuse with an error 409 that says why |
| `pipeline_changed(db, id, fields)` | In the transaction that changes a pipeline | Must not commit |
| `after_commit()` | After a change of a camera or pipeline | To read again what it keeps in memory |
| `metrics(db)` | At `/metrics` | Names begin with `nightglass_<name>_`. An error leaves out only these |
| `dashboard` | In the browser | A folder of files, served at `/extensions/<name>/` with the same headers as the dashboard |

Settings are read by the extension itself, from environment variables that begin with its name.

### Database

- Tables of an extension begin with its name. It never changes a table of the base.
- Its foreign keys to tables of the base use `ON DELETE CASCADE`. So the base can delete a camera or pipeline
  when the extension is not installed any more. While it is installed, `before_delete` can refuse that first.
- The base never drops tables of an extension. Without the extension they stay and are not used.
- `alembic check` of the base only looks at tables of the base.

### Dashboard

`GET /api/v1/extensions` lists the name, version and script of each extension. The dashboard loads these scripts
with `import()`, which its Content Security Policy already allows, as they come from the same address.

A script exports any of: `navigation` (links), `routes` (pages), and `liveLayer` (something that is drawn over
the picture on the live page, and a part below it). It may import the modules that `js/extension-kit.js` exports,
and no others. When a script cannot be loaded, the dashboard works as without it and says so on the System page.

### When something is wrong

| What | Then |
|---|---|
| Wrong interface, taken path, migration that fails, `start` that fails | The backend does not start and says which extension it was. Counting on something that silently does not run is worse |
| Error in `on_events` or `metrics` | Logged at most once a minute and counted in `nightglass_extension_errors_total`. The base goes on |
| Error in `before_delete` or `pipeline_changed` | The change is not made, and the API answers 500 |

### Image

An extension is a second image that begins with that of the backend and adds its package. A second Compose file
names this image for `backend` and `migrate`. The files of the base stay as they are.

## How it is tested

The base has a small extension only for its tests. It uses each part once: a table, a route, a refused deletion,
a metric, a page. The tests run the base without it, with it, after it was removed with its data still in the
database, and with one that fails in each part.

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
