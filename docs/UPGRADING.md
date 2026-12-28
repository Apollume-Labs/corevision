# Upgrading

## To the version with a login

For everybody who runs a version from before the login. Cameras, models, pipelines and settings stay. Nightglass is off for
a few minutes, and **pipelines that run now must be started again by hand**.

### What changes for you

| Before | Now | What to do |
|---|---|---|
| Everybody on this computer could open the dashboard | It asks for a name and a password | Make the account with the setup code from the log, step 5 below |
| Other programs could use the API, `/metrics` and `/openapi.json` as they liked | Without a login or a token they get 401 | Make an API token for each one, see [The login](DEPLOYMENT.md#the-login) |
| `/docs` and `/redoc` showed the API | `/docs` is off, `/redoc` is gone: their scripts came from a public server | Use `/openapi.json`, or set `API_DOCS=true` in `.env` |
| `/health/ready` was open | It needs a token too. `/health` and `/health/live` stay open, and `/health` no longer shows the version | For a check whether Nightglass runs, use `/health/live` |
| Previews on ports 8888 (HLS) and 8889 (WebRTC) | Only through the backend: `/preview/{pipeline_id}/` on port 8000, with a login or token | Change the address in your own pages and players |
| RTSP on ports 8601 to 8620 | Not published | Add `compose.rtsp.yml`, see below |
| `PREVIEW_WEBRTC_URL`, `PREVIEW_HLS_URL` and `PREVIEW_ORIGINS` in `.env` | Not used any more | Remove them. They do no harm |

A token that can only look (`read`) is enough for Prometheus and for watching. A program that starts pipelines or changes
something needs one with `control`.

**RTSP for a player such as VLC.** Add the second file to each `up`:

```
docker compose -f docker-compose.yml -f compose.rtsp.yml --profile gpu up --build -d
```

RTSP has no login. Every program on this computer can then watch the cameras.

### Upgrade

Leave out `--profile gpu` if you do not use it.

1. Write down the version you have now:

   ```
   git rev-parse HEAD
   ```

2. Save the database, next to the folder of Nightglass. The file holds the passwords of your cameras, so keep it private:

   ```
   docker compose exec postgres sh -c "pg_dump -U nightglass -Fc -f /tmp/nightglass.dump nightglass"
   docker compose cp postgres:/tmp/nightglass.dump ../nightglass-before-login.dump
   ```

3. Get the new version with `git pull`.
4. Start it. The new tables are made by themselves:

   ```
   docker compose --profile gpu up --build -d
   ```

5. Read the setup code in the log, open <http://localhost:8000/> and make your account:

   ```
   docker compose logs backend
   ```

6. Give your other programs their tokens, and start your pipelines again. For up to a minute a pipeline can still show that
   it runs. Then it shows "The video runtime was restarted", and you can start it.

### Go back

The version before has no login: everybody on this computer can then open it again. The account and all API tokens are
removed. Cameras, models and pipelines stay, also those you added since.

1. Stop the backend, and take the tables of the login out of the database. Do this **before** you change the version:

   ```
   docker compose stop backend
   docker compose run --rm migrate python -m alembic downgrade c4e27a91b3d8
   ```

   Is there no file that begins with `c4e27a91b3d8` in `backend/alembic/versions` of your old version? Then it needs
   an older database. Only stop the backend, and after `git checkout` put the saved database back, see the end of this page.

2. Change to the version you wrote down, and start it. Leave `compose.rtsp.yml` out, as it does not exist there:

   ```
   git checkout <the version you wrote down>
   docker compose --profile gpu up --build -d
   ```

3. Start your pipelines again, as after the upgrade.

**Step 1 forgotten?** Then `migrate` ends with `Can't locate revision identified by 'e7a1d94c20f6'`, and the backend does
not start. Nothing is lost. Change to the new version again with `git checkout -`, build it with
`docker compose build migrate`, and begin with step 1.

**Only if the database is damaged**, put the saved one back. Everything since then is lost. Do it with the old version checked
out and the backend stopped:

```
docker compose cp ../nightglass-before-login.dump postgres:/tmp/nightglass.dump
docker compose exec postgres sh -c "dropdb -U nightglass --force nightglass && createdb -U nightglass nightglass && pg_restore -U nightglass -d nightglass /tmp/nightglass.dump"
```
