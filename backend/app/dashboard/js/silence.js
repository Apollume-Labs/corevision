// How long a camera may send no event before it counts as silent, in milliseconds.
//
// Frames that `infer_interval` skips send no event: with 300 at 25 frames per second, one comes every
// 12 seconds. `fps` is the camera's rate as the API measures it (average of 10 s), or null when it is
// not known now.
const LEAST = 4000;
const EVENTS = 3; // so many in a row must be missing

export function silentAfter(inferInterval, fps) {
  if (!Number.isFinite(fps)) {
    // Cannot tell silence from waiting. The camera's status still says when it is offline.
    return inferInterval > 0 ? Infinity : LEAST;
  }
  if (fps <= 0) return LEAST; // no frame at all for 10 s
  return Math.max(LEAST, (EVENTS * 1000 * (inferInterval + 1)) / fps);
}
