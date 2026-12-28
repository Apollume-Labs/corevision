# 0006. A login for the dashboard and the API

Status: proposed, 2026-12-27. It is built, and was reviewed by somebody who did not write it. What they found is
fixed. Still open is the list "To be tried before it is accepted".

## Context

Without a login, Nightglass is safe only because every port is on 127.0.0.1 and requests from foreign web
pages are refused. Whoever wants to look at it from another computer has to put a proxy with a login in front.

The login must protect the dashboard, the API, the events and the live video, for people and for other programs.

What it does not protect against: somebody who controls the computer that Nightglass runs on. They can read the
database and the video in any case.

## Decision

### One administrator

- There is one account. More accounts and roles are not part of this, but the table has room for them.
- There is no default password. While there is no account, the API answers 401 with the code `setup_required` to
  everything except the setup itself.
- At a start without an account the backend writes a **setup code** into its log (128 random bits, valid until it is used or
  the backend starts again). The first page asks for it together with a name and a password. So somebody
  who only reaches the port first cannot take over the installation.
- Whoever forgets the password runs `docker compose exec backend python -m app.reset_login`. It needs access to
  the computer, removes the account and all sessions, and prints a new setup code. API tokens stay unless `--tokens` is given.

### Password

- scrypt with N = 2^17, r = 8, p = 1, which takes 128 MiB for each hash. It is one of the settings that OWASP names, and it
  is part of Python. The settings are stored with the hash, and an old hash is replaced at the next login.
- At most two hashes are computed at once, so that many attempts cannot fill the memory. Others wait at most 2 s, then
  get 429.
- 15 to 128 characters, all of them allowed and none demanded, nothing cut off. Refused is what is little
  more than the account name, the product name, a well-known password, a row such as 1234 or qwerty, or a repeated part.
  Nothing is sent to another service to check it.

### Session

- 256 random bits from `secrets`. The database holds only their SHA-256, so a copy of it opens no session.
- A new session at each login. It ends after 7 days, or after 12 hours without a request. An open dashboard asks
  all the time and so stays logged in until the 7 days are over. Watching alone does not count, as nobody
  can tell whether the browser at the other end is still open.
- Log out, "log out everywhere" and a changed password remove sessions in the database, and so at once.
- The cookie is `HttpOnly`, `SameSite=Strict`, `Path=/`, without `Domain`.
  - When the page was opened over https, which its `Origin` says, it is `Secure` and its name begins with `__Host-`.
  - Over http, login works only when the page was opened on a loopback address. From another
    address it answers 403 `https_required`, as password and cookie would be readable on the way.
- Cookies do not know ports. Another program on `localhost` gets the cookie when the browser opens it. The
  documentation says so and recommends a host name of its own.

### Requests of other web pages

The checks of host and origin stay. In addition, a request that changes something and uses the cookie must have
`Origin` with the own address, or, when it is missing, `Sec-Fetch-Site: same-origin`. Without both it is refused. This also covers pages
on another port of the same host, which `SameSite` does not. A WebSocket with the cookie must have `Origin`.
Requests that change something are never `GET`, and bodies are only taken as JSON.

### Guessing

- After 5 wrong passwords each further attempt has to wait: 1 s, then twice as long each time, at most 60 s. The answer is 429 with
  `Retry-After`. The number is in the database, so a restart does not forget it, and a correct login or
  a quiet hour resets it.
- A browser that has logged in before gets a second cookie, valid for a year. It opens nothing, but its attempts are
  counted on their own (in memory). So strangers who keep guessing do not make the administrator wait there. The
  cookie is a random name, sealed with the stored password hash, so nobody can make one up and it ends with the password.
- Changing the password asks for the old one. After 5 wrong ones the next attempt ends that session.
- It counts for the account, not for the address, because behind a proxy all addresses can look the same.
- **What remains:** while somebody keeps guessing, a browser that never logged in before may not get in at all, also with
  the right password. Sessions that are open go on, known browsers get in, and `reset_login` always works.
- A wrong name and a wrong password get the same answer after the same work.

### API tokens

- For other programs, sent as `Authorization: Bearer ng_...`. Never in an address, as addresses end up in logs.
- 256 random bits, shown once, stored as SHA-256. Each has a name, a scope, and an optional end. The list shows when it was last
  used, to the hour.
- Scopes: `read` (all `GET`, events and `/metrics`) and `control` (also changes). No token can
  change the account, sessions or tokens.
- With a token, the cookie is ignored and the check of the origin for cookies is not needed.

### Closed unless opened

One middleware checks every request before the routes do. Open without a login are only:

| Path | Why |
|---|---|
| `/health/live`, `/health` without the version | The container check |
| The files of the dashboard and of extensions | They hold no data. The login page is one of them |
| `POST /api/v1/session`, `POST /api/v1/setup`, `GET /api/v1/session` | To log in, and to know which page to show |

A route of an extension is closed like all others. A test asks every known route without a login and expects
401, so a new one cannot be forgotten. `/internal/` stays on its own port, as today.

An open WebSocket is closed with 4401 when its session or token ends, at most 5 s later.

### Live video

Today the browser gets the video from MediaMTX on the ports 8888 and 8889, which know nothing of a login.

- The backend passes these requests on, below `/preview/{pipeline_id}/`: the offer and the end of a WebRTC connection, and the small
  files of HLS. They come from the same address as the dashboard, so the cookie works for them, also in a player that
  cannot send headers.
- The ports 8888 and 8889 are not published any more. Of MediaMTX only the port of the WebRTC video stays (8189).
  It sends video only for a connection whose offer went through the backend.
- The backend remembers which connection belongs to which session or token, and ends it in MediaMTX when that ends.
- One login can have at most 20 connections, and 20 requests for video that are not over yet. Each has at most a minute. So nobody can use up
  what the others need, and slow readers cannot keep a connection of somebody else from being ended.
- Above that number the oldest connection of the login ends. Before that, the backend asks MediaMTX which of them are still there,
  because a page that is closed or loaded again does not say so. MediaMTX itself can need a while to notice.
  One login does this once at a time and for at most 5 s. If MediaMTX ends no connection, the new one is refused.
- MediaMTX asks browsers to keep a cookie for HLS. The backend skips that and keeps none. MediaMTX then writes its session into
  the addresses in the playlist.
- That list is in memory. So the backend ends all of them when it stops, and the dashboard connects again by itself. After a
  crash of the backend, who was watching can go on until the page is closed or MediaMTX restarts.
- The picture itself does not go through the backend with WebRTC, only with HLS.
- The RTSP addresses `rtsp://127.0.0.1:8601` to `8620` have no login of their own. They are **not published any
  more by default**. Whoever needs them adds `compose.rtsp.yml`, which says what that means.

### What is written down

Setup, login, failed login, log out, changed password, and each token that is made or removed: with the time, in the log. The line of the same request
adds the address that the connection comes from (behind Docker or a proxy that is their address). Never passwords, codes, cookies or tokens. The log hides `ng_...` like
camera passwords. The first ones and the setup code are written at every `LOG_LEVEL`, the lines of requests from `INFO` on.

### Tables

| Table | Columns |
|---|---|
| `accounts` | id, name, password_hash, failures, last_failure_at, created_at, changed_at |
| `sessions` | id, account_id, token_hash, created_at, last_used_at (written at most once a minute) |
| `api_tokens` | id, name, scope, token_hash, created_at, expires_at, last_used_at |
| `setup_code` | id (always 1), code_hash |

## What changes for those who use it already

- After the update, the first page asks for the setup code. Pipelines go on meanwhile.
- Programs that use the API, and Prometheus, need a token.
- `PREVIEW_WEBRTC_URL`, `PREVIEW_HLS_URL` and `PREVIEW_ORIGINS` are not needed any more.
- RTSP players need `compose.rtsp.yml`.

## Still open: the ports for administration

PostgreSQL (5432, with a password) and Triton (8001 and 8002, without one) stay published on 127.0.0.1. Any
program on the computer can reach Triton. They are not needed for use, so they should move into a Compose file for
development. This is a separate change.

## To be tried before it is accepted

1. WHEP through the backend, with the media port as the only one that is published.
2. HLS through the backend in Safari or another browser that plays it by itself.
3. That ending a connection in MediaMTX stops the picture, and how soon.
4. How long one hash takes on the smallest computer that is supported.
5. That the browsers in use keep the cookie on `http://localhost` and `http://127.0.0.1`.

## Alternatives not taken

| Alternative | Why not |
|---|---|
| MediaMTX asks the backend for each viewer (`authMethod: http`) | It gets name, password and token, but its documentation names no cookies. A player that plays HLS by itself cannot send a token as header, and one in the address ends up in logs. It also needs two more open ports |
| Argon2id for passwords | A little stronger, and what OWASP names first. It would need another compiled package. The stored settings leave the way open |
| Signed tokens without a table (JWT) for sessions | They cannot be ended at once without a table, and then have no advantage |
| Basic authentication | No log out, and the browser sends the password each time |
| Locking the account after wrong passwords | Anybody could lock out the administrator |
| Whoever opens the page first makes the account | Somebody else could be first |
| A password from `.env` | It stays in a file in clear text, and many would keep an example |
| Login through another service (OpenID Connect) | Useful for companies later. It needs a server that a home user does not have |

## Sources

[OWASP: password storage](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html),
[sessions](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html),
[cross-site requests](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html),
[authentication](https://cheatsheetseries.owasp.org/cheatsheets/Authentication_Cheat_Sheet.html);
[MediaMTX: authentication](https://mediamtx.org/docs/features/authentication).
