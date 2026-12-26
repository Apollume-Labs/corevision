# Security

## Report a vulnerability

Please do not open a public issue. Use **Security > Report a vulnerability** on the
GitHub page of this repository, which opens a private conversation with the maintainers.
Only the latest version gets fixes.

## What to know when you run Nightglass

- **There is no login.** Anyone who reaches the API controls it. Compose therefore
  publishes every port on 127.0.0.1 only. Do not change that without putting a proxy with
  authentication in front.
- **The backend connects to addresses its users choose.** Saving a camera makes the server open
  a connection to it. Only the networks in `CAMERA_ALLOWED_NETWORKS` are contacted, by default
  the private ranges; loopback, link-local (cloud metadata) and public addresses are refused. The
  name is looked up once and the connection goes to the address that was checked. Still, someone
  with access to the API can find out which hosts and ports answer inside the allowed networks:
  narrow the setting to your camera network if that matters.
- **Camera passwords are stored in clear text** in the database, because the cameras need them.
  They are masked in API responses, errors and logs. The stored password is never sent to another
  host, port or user than the one it was saved for.
- **RTSP is not encrypted.** With `rtsps://` the connection is encrypted but the certificate is not
  verified, as cameras use self-signed ones. The connection check prefers digest login, which does
  not send the password; a camera that only offers basic login receives it.
- **`.env` holds the database password.** Git ignores it. Keep it private.
