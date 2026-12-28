// Plays a live preview: WebRTC first, HLS when no picture arrives in time, then from the start again.
// It says "live" only while new frames really arrive.

const DEFAULTS = { firstFrame: 5000, stall: 3000, tick: 250, retry: [2000, 4000, 8000, 15000] };

const wait = (ms, signal) =>
  new Promise((resolve) => {
    if (signal.aborted) return resolve();
    const done = () => {
      clearTimeout(timer);
      signal.removeEventListener("abort", done);
      resolve();
    };
    const timer = setTimeout(done, ms);
    signal.addEventListener("abort", done);
  });

// `transports`: [{ name, open(video, signal) }], where open resolves to a function that closes.
// `frames(video)` is the number of frames shown so far.
export function createPlayer(
  video,
  transports,
  onState,
  { frames = countFrames, isHidden = () => document.hidden, times = {} } = {},
) {
  const t = { ...DEFAULTS, ...times };
  const life = new AbortController();
  const report = (state, via = null) => {
    if (!life.signal.aborted) onState({ state, via });
  };

  // Plays one transport until it breaks. Resolves to whether a picture was seen.
  async function play(transport) {
    const attempt = new AbortController();
    const cancel = () => attempt.abort();
    life.signal.addEventListener("abort", cancel);
    let close = null;
    let failed = false;
    let seen = false;
    const opening = transport.open(video, attempt.signal).then(
      (closer) => {
        close = closer;
        if (attempt.signal.aborted) closer();
      },
      () => {
        failed = true;
      },
    );
    let last = frames(video);
    let changed = Date.now();
    while (!attempt.signal.aborted && !failed) {
      await wait(t.tick, attempt.signal);
      const now = Date.now();
      const count = frames(video);
      if (count !== last && count > 0 && !attempt.signal.aborted) {
        changed = now;
        if (!seen) {
          seen = true;
          report("live", transport.name);
        }
      } else if (isHidden()) {
        changed = now; // browsers do not count frames in a hidden page
      } else if (now - changed > (seen ? t.stall : t.firstFrame)) break;
      last = count;
    }
    if (seen) report("stalled");
    life.signal.removeEventListener("abort", cancel);
    if (!attempt.signal.aborted) {
      attempt.abort();
      close?.();
    } else close?.();
    void opening;
    return seen;
  }

  async function run() {
    let rounds = 0;
    report("connecting");
    while (!life.signal.aborted) {
      let seen = false;
      for (const transport of transports) {
        seen = await play(transport);
        if (seen || life.signal.aborted) break;
      }
      if (life.signal.aborted) return;
      if (seen) {
        rounds = 0;
        await wait(t.retry[0] / 4, life.signal);
        continue;
      }
      report("failed");
      await wait(t.retry[Math.min(rounds, t.retry.length - 1)], life.signal);
      rounds += 1;
    }
  }

  run();
  return { close: () => life.abort() };
}

function countFrames(video) {
  return video.getVideoPlaybackQuality?.().totalVideoFrames ?? Math.round(video.currentTime * 1000);
}

// WebRTC with WHEP: one POST with the offer, the answer comes back.
export function webrtc(url) {
  return {
    name: "webrtc",
    async open(video, signal) {
      const peer = new RTCPeerConnection();
      let session = null;
      const close = () => {
        peer.close();
        removeEventListener("pagehide", close);
        video.srcObject = null;
        if (session) fetch(session, { method: "DELETE", keepalive: true }).catch(() => {});
        session = null;
      };
      try {
        addEventListener("pagehide", close); // otherwise the place stays taken until the media service notices
        peer.addTransceiver("video", { direction: "recvonly" });
        peer.ontrack = ({ track, streams }) => {
          if (signal.aborted) return;
          video.srcObject = streams[0] ?? new MediaStream([track]);
          video.play().catch(() => {});
        };
        await peer.setLocalDescription(await peer.createOffer());
        await gathered(peer, signal);
        const response = await fetch(url, {
          method: "POST",
          headers: { "Content-Type": "application/sdp" },
          body: peer.localDescription.sdp,
          signal,
        });
        if (response.status !== 201) throw new Error(`WHEP answered ${response.status}`);
        const location = response.headers.get("Location");
        if (location) session = sameOrigin(location, url);
        await peer.setRemoteDescription({ type: "answer", sdp: await response.text() });
        return close;
      } catch (error) {
        close();
        throw error;
      }
    },
  };
}

function sameOrigin(location, url) {
  const session = new URL(location, url);
  return session.origin === new URL(url).origin ? session.href : null;
}

function gathered(peer, signal) {
  if (peer.iceGatheringState === "complete") return Promise.resolve();
  const complete = new Promise((resolve) => {
    peer.addEventListener("icegatheringstatechange", () => {
      if (peer.iceGatheringState === "complete") resolve();
    });
  });
  return Promise.race([complete, wait(1000, signal)]);
}

// HLS, only where the browser plays it by itself. No player library is shipped for the others.
export function hls(url) {
  return {
    name: "hls",
    async open(video) {
      if (!video.canPlayType("application/vnd.apple.mpegurl")) throw new Error("HLS is not supported");
      video.srcObject = null;
      video.src = url;
      video.play().catch(() => {});
      return () => {
        video.removeAttribute("src");
        video.load();
      };
    },
  };
}
