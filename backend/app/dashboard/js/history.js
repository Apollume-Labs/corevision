// How many objects of each kind were in view during the last minutes, by camera. Only pure code.
//
// One value for each second: the scores of the picture that had the most of a kind. So the count can be
// asked for any minimum score later.

export const SPAN = 300; // seconds

export class History {
  #cameras = new Map(); // camera -> Map(second -> Map(class -> scores)), oldest first

  add(event, now = Date.now()) {
    if (!event || !Array.isArray(event.detections)) return;
    const second = Math.floor(now / 1000);
    const camera = this.#cameras.get(event.camera_id) ?? new Map();
    this.#cameras.set(event.camera_id, camera);
    const found = new Map();
    for (const { class: name, score } of event.detections) {
      if (typeof name !== "string" || !Number.isFinite(score)) continue;
      if (found.has(name)) found.get(name).push(score);
      else found.set(name, [score]);
    }
    const kept = camera.get(second) ?? new Map();
    camera.set(second, kept);
    for (const [name, scores] of found) if (scores.length > (kept.get(name)?.length ?? 0)) kept.set(name, scores);
    for (const old of camera.keys()) {
      if (old > second - SPAN) break;
      camera.delete(old);
    }
  }

  // Kinds with the most first: [{ name, points }], one point for each second up to now. A point is null
  // when the camera sent nothing then, so that a gap is not shown as "nothing was there".
  lanes(camera, { min = 0, most = 4, now = Date.now() } = {}) {
    const seconds = this.#cameras.get(camera) ?? new Map();
    const last = Math.floor(now / 1000);
    const names = new Map(); // name -> all counts together
    const enough = (scores) => scores.filter((score) => score >= min).length;
    for (const [second, kinds] of seconds) {
      if (second <= last - SPAN) continue;
      for (const [name, scores] of kinds) {
        const n = enough(scores);
        if (n > 0) names.set(name, (names.get(name) ?? 0) + n);
      }
    }
    return [...names]
      .sort(([a, x], [b, y]) => y - x || a.localeCompare(b))
      .slice(0, most)
      .map(([name]) => ({
        name,
        points: Array.from({ length: SPAN }, (_, i) => {
          const kinds = seconds.get(last - SPAN + 1 + i);
          return kinds ? enough(kinds.get(name) ?? []) : null;
        }),
      }));
  }
}
