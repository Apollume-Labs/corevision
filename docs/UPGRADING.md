# Upgrading

## From Nightglass, the version without a login

Cameras, models, pipelines and settings can be taken along. The program is off for a few minutes, and **pipelines that run
now must be started again by hand**.

The new version has the name CoreVision everywhere, also for its containers and its database. So it begins with an empty
database of its own, and the steps below put your data into it. **The old database is not touched.** It stays on the
computer until you delete it yourself.

### What changes for you

| Before | Now | What to do |
|---|---|---|
| Everybody on this computer could open the dashboard | It asks for a name and a password | Make the account with the setup code from the log, step 5 below |
| Other programs could use the API, `/metrics` and `/openapi.json` as they liked | Without a login or a token they get 401 | Make an API token for each one, see [The login](DEPLOYMENT.md#the-login) |
| `/docs` and `/redoc` showed the API | `/docs` is off, `/redoc` is gone: their scripts came from a public server | Use `/openapi.json`, or set `API_DOCS=true` in `.env` |
| `/health/ready` was open | It needs a token too. `/health` and `/health/live` stay open, and `/health` no longer shows the version | For a check whether CoreVision runs, use `/health/live` |
| Previews on ports 8888 (HLS) and 8889 (WebRTC) | Only through the backend: `/preview/{pipeline_id}/` on port 8000, with a login or token | Change the address in your own pages and players |
| RTSP on ports 8601 to 8620 | Not published | Add `compose.rtsp.yml`, see below |
| Metrics began with `nightglass_` | They begin with `corevision_` | Change the names in your Prometheus rules and in Grafana |
| `PREVIEW_WEBRTC_URL`, `PREVIEW_HLS_URL` and `PREVIEW_ORIGINS` in `.env` | Not used any more | Remove them. They do no harm |

A token that can only look (`read`) is enough for Prometheus and for watching. A program that starts pipelines or changes
something needs one with `control`.

**RTSP for a player such as VLC.** Add the second file to each `up`:

```
docker compose -f docker-compose.yml -f compose.rtsp.yml --profile gpu up --build -d
```

RTSP has no login. Every program on this computer can then watch the cameras.

### Upgrade

Leave out `--profile gpu` if you do not use it. Do the steps in this order: the first four use the old version.

1. Write down the version you have now:

   ```
   git rev-parse HEAD
   ```

2. Save the database, next to the folder of the program. The file holds the passwords of your cameras, so keep it private:

   ```
   docker compose exec postgres sh -c "pg_dump -U nightglass -Fc -f /tmp/before.dump nightglass"
   docker compose cp postgres:/tmp/before.dump ../before-corevision.dump
   ```

3. Stop the old version. **Do not add `-v`**, because that deletes its database:

   ```
   docker compose --profile gpu down
   ```

4. Get the new version with `git pull`. Your `.env` stays as it is.
5. Start the new database alone, and put your data into it. This replaces everything that is in the new database:

   ```
   docker compose up -d --wait postgres
   docker compose cp ../before-corevision.dump postgres:/tmp/before.dump
   docker compose exec postgres sh -c "dropdb -U corevision --force corevision && createdb -U corevision corevision && pg_restore -U corevision -d corevision --no-owner --no-privileges /tmp/before.dump"
   ```

6. Start everything. The new tables are made by themselves:

   ```
   docker compose --profile gpu up --build -d
   ```

7. Read the setup code in the log, open <http://localhost:8000/> and make your account:

   ```
   docker compose logs backend
   ```

8. Give your other programs their tokens, and start your pipelines again.

**You started the new version before step 2?** Nothing is lost. Stop it with `docker compose --profile gpu down`, change to
the old version with `git checkout <old version>`, start it, and begin with step 1.

### Go back

The old version still has its own database, as it was at step 3. What you added since then is only in the new one. The old
version has no login: everybody on this computer can then open it again.

```
docker compose --profile gpu down
git checkout <the version you wrote down>
docker compose --profile gpu up --build -d
```

Leave `compose.rtsp.yml` out, as it does not exist there. Start your pipelines again.

### Clean up later

When the new version works and you need the old data no more, delete `before-corevision.dump` and the old volume. **This
cannot be undone.** `docker volume ls` shows its name, normally `nightglass_postgres_data`:

```
docker volume rm nightglass_postgres_data
```
