// Turns one event per camera and frame, up to hundreds a second, into a short list of what was seen.
//
// With a tracker, one object on one camera is one entry. Without one, all objects of a class on a
// camera share an entry, which ends when the class has been gone for a moment.

const GAP = 2; // seconds

export class Sightings {
  #entries = new Map(); // key -> entry, oldest first
  #run = 0;
  #nextId = 1;

  constructor(limit = 200) {
    this.limit = limit;
    this.dropped = 0;
  }

  get size() {
    return this.#entries.size;
  }

  // Returns whether anything was added or changed. Events that make no sense are ignored.
  add(event, now = Date.now()) {
    if (!event || !Array.isArray(event.detections) || !Number.isFinite(event.ts)) return false;
    const groups = new Map();
    for (const d of event.detections) {
      if (typeof d?.class !== "string" || !Number.isFinite(d.score)) continue;
      const tracked = Number.isInteger(d.track_id);
      const key = `${this.#run}|${event.camera_id}|${tracked ? `#${d.track_id}` : d.class}`;
      const group = groups.get(key);
      if (group) {
        group.count += 1;
        if (d.score > group.score) group.score = d.score;
      } else {
        groups.set(key, { class: d.class, score: d.score, track: tracked ? d.track_id : null, count: 1 });
      }
    }
    for (const [key, group] of groups) this.#merge(key, group, event, now);
    return groups.size > 0;
  }

  #merge(key, group, event, now) {
    const entry = this.#entries.get(key);
    if (entry && (group.track !== null || event.ts - entry.last <= GAP)) {
      if (event.ts < entry.last) return; // came late
      entry.last = event.ts;
      entry.heard = now;
      entry.count = Math.max(entry.count, group.count);
      if (group.score > entry.score) {
        entry.score = group.score;
        entry.class = group.class; // the best view decides what it is
      }
      return;
    }
    if (entry) {
      // The class came back after a pause. The old entry stays in the list under another key.
      this.#rekey(key, `${key}|${entry.id}`);
    }
    this.#entries.set(key, {
      id: this.#nextId++,
      camera: event.camera_id,
      class: group.class,
      track: group.track,
      count: group.count,
      score: group.score,
      first: event.ts,
      last: event.ts,
      heard: now,
      run: this.#run,
    });
    while (this.#entries.size > this.limit) {
      // Not the oldest one: an object that is still in view would come back as a new one.
      let gone = null;
      for (const [k, e] of this.#entries) if (gone === null || e.last < this.#entries.get(gone).last) gone = k;
      this.#entries.delete(gone);
      this.dropped += 1;
    }
  }

  // Map has no rename that keeps the order, so build it again. This is rare.
  #rekey(from, to) {
    this.#entries = new Map([...this.#entries].map(([key, entry]) => [key === from ? to : key, entry]));
  }

  // Track numbers begin again with every start of a pipeline.
  newRun() {
    this.#run += 1;
  }

  // Newest first. `live` says whether events arrive now: without them nothing counts as in view.
  rows({ camera = null, name = null, min = 0, live = true, now = Date.now() } = {}) {
    const rows = [];
    for (const entry of this.#entries.values()) {
      if (camera !== null && entry.camera !== camera) continue;
      if (name !== null && entry.class !== name) continue;
      if (entry.score < min) continue;
      rows.push({ ...entry, inView: live && entry.run === this.#run && now - entry.heard < GAP * 1000 });
    }
    return rows.reverse();
  }
}
