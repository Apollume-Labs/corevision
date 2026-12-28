// Which object the live page is about. Only pure code, no page and no network.

const usable = (d) => Array.isArray(d?.xyxy) && d.xyxy.length === 4 && d.xyxy.every(Number.isFinite) && Number.isFinite(d.score);
const area = ([left, top, right, bottom]) => Math.max(0, right - left) * Math.max(0, bottom - top);

// The one that is followed, or else the one the model is most sure of. It stays the same while it is in
// view, so that the page does not jump between objects that are about as sure.
export function pick(detections, { followed = null, before = null, min = 0 } = {}) {
  const all = detections.filter((d) => usable(d) && d.score >= min);
  const same = (track) => (track === null ? undefined : detections.find((d) => usable(d) && d.track_id === track));
  if (followed !== null) return same(followed) ?? null;
  const known = before === null ? undefined : all.find((d) => d.track_id === before);
  return known ?? all.sort((a, b) => b.score - a.score)[0] ?? null;
}

// What is at this place of the camera's own picture. The smallest one: it can be in front of a large one.
export function at(detections, x, y, min = 0) {
  return (
    detections
      .filter((d) => usable(d) && d.score >= min && x >= d.xyxy[0] && x <= d.xyxy[2] && y >= d.xyxy[1] && y <= d.xyxy[3])
      .sort((a, b) => area(a.xyxy) - area(b.xyxy))[0] ?? null
  );
}

// The next object with a number, from left to right. For the keyboard, and to go through all of them.
export function next(detections, track, min = 0) {
  const all = detections.filter((d) => usable(d) && Number.isInteger(d.track_id) && d.score >= min).sort((a, b) => a.xyxy[0] - b.xyxy[0]);
  return all.length === 0 ? null : all[(all.findIndex((d) => d.track_id === track) + 1) % all.length];
}

// A square around an object with some of its surroundings, as parts of the picture (0 to 1). It never leaves
// the picture: at the edge it moves inwards.
export function around([left, top, right, bottom], width, height, margin = 1.35) {
  const size = Math.min(Math.max(right - left, bottom - top) * margin, width, height);
  const place = (middle, all) => Math.min(Math.max(0, middle - size / 2), all - size);
  return { left: place((left + right) / 2, width) / width, top: place((top + bottom) / 2, height) / height, width: size / width, height: size / height };
}
