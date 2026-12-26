// Answers the WebRTC offers that the mock server received, with a clip played in a loop.
const peers = [];
const clips = new Map();

async function track(clip) {
  if (!clips.has(clip)) {
    const video = document.createElement("video");
    Object.assign(video, { src: clip, loop: true, muted: true, width: 320 });
    document.body.append(video);
    await video.play();
    clips.set(clip, video);
  }
  return clips.get(clip).captureStream().getVideoTracks()[0];
}

async function answer({ id, port, clip, sdp }) {
  const peer = new RTCPeerConnection();
  await peer.setRemoteDescription({ type: "offer", sdp });
  const picture = await track(clip);
  peers.push({ peer, port, picture, sender: peer.addTrack(picture) });
  await peer.setLocalDescription(await peer.createAnswer());
  if (peer.iceGatheringState !== "complete") {
    await new Promise((resolve) => {
      peer.onicegatheringstatechange = () => peer.iceGatheringState === "complete" && resolve();
      setTimeout(resolve, 1000);
    });
  }
  await fetch(`/answers/${id}`, { method: "POST", body: peer.localDescription.sdp });
}

for (;;) {
  try {
    const { offers, running, frozen } = await (await fetch("/offers")).json();
    if (!frozen) offers.forEach(answer);
    for (const { peer, port } of peers) if (!running.includes(port)) peer.close();
    // Without a track nothing is sent. A paused video would go on sending its last frame.
    for (const { peer, sender, picture } of peers) {
      if (peer.connectionState === "connected") await sender.replaceTrack(frozen ? null : picture);
    }
  } catch {
    // The mock server is not running now.
  }
  await new Promise((resolve) => setTimeout(resolve, 300));
}
