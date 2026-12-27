# Security

## Report a vulnerability

Please do not open a public issue. Use **Security > Report a vulnerability** on the
GitHub page of this repository, which opens a private conversation with the maintainers.
Only the latest version gets fixes.

## What to know when you run Nightglass

- **There is no login.** Anyone who reaches the API controls it. Compose therefore
  publishes every port on 127.0.0.1 only. Do not change that without putting a proxy with
  authentication in front.
- **Other web pages are kept out.** As there is no login, a page you visit could otherwise use the
  API through your browser. Requests are refused when their host name is not in `ALLOWED_HOSTS`, or
  when they come from a web page on another address than the API's own. `ALLOWED_ORIGINS` is only for
  a proxy that changes the Host header; it does not turn on CORS. This also holds for WebSockets. It does not stop programs on your computer.
- **The backend and the video runtime trust each other without a password**, over the network inside
  Compose. The runtime reports to port 8001 of the backend, which serves nothing else, and port 8000
  does not take reports. The runtime's own port 8080 takes camera passwords. Never publish 8001 or
  8080. Other containers in the same Docker network can reach both.
- **The backend connects to addresses its users choose.** Saving a camera makes the server open
  a connection to it. Only the networks in `CAMERA_ALLOWED_NETWORKS` are contacted, by default the
  private ranges; public and link-local addresses are refused. The metadata addresses
  of Amazon, Google, Azure and Alibaba Cloud are refused always, also inside an allowed network. The name is looked up
  once and the connection goes to the address that was checked. What this does not prevent:
  - Someone with access to the API can find out which hosts and ports answer inside these networks.
  - The backend's own database, Triton and the video runtime are refused, but other
    containers on the same Docker network are inside the private ranges, so they can be reached. In the
    first seconds after a start, before the refused addresses are known, no camera is contacted.
  - Loopback addresses are refused, but they mean the container. Docker Desktop also gives your
    computer a private address (`host.docker.internal`), and through it the backend can reach
    programs that listen on 127.0.0.1 on your computer.

  Set `CAMERA_ALLOWED_NETWORKS` to just your camera network to close these.
- **Camera passwords are stored in clear text** in the database, because the cameras need them.
  They are masked in API responses, errors and logs, also when they are a parameter with a usual
  name such as `password=`, `pwd=` or `p=`. The stored password is never sent to another host or port
  than the one it was saved for. What cannot be recognised, and is shown:
  - a secret that is an ordinary part of the path, or a parameter with an unusual name
  - a secret typed as the user name, without a colon, when it has only letters, digits, `.`, `-` and `_`
  - in a password parameter, what follows a `&` when it contains a `=`. Write `&` as `%26`
  - a secret sent as the name of a JSON field, when it looks like a name. Only the sender sees it, in
    the error message, and it is not logged
- **RTSP is not encrypted.** With `rtsps://` the connection is encrypted but the certificate is not
  verified, as cameras use self-signed ones. The connection check prefers digest login, which does
  not send the password; a camera that only offers basic login receives it.
- **`.env` holds the database password.** Git ignores it. Keep it private.
