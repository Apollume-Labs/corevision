// Turns one event per camera and frame, up to hundreds a second, into a short list of what was seen.
//
// With a tracker, one object on one camera is one entry. Without one, all objects of a class on a
// camera share an entry, which ends when the class has been gone for a moment.

const GAP = 2; // seconds

export class Sightings {
  #entries = new Map(); // key -> entry, oldest first
  #run = 0;
  #nextId = 1;
  #latest = new Map(); // camera -> { ts, before }, its last two events
  skipsFrames = false; // events come seconds apart, because the pipeline checks only some frames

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
    const before = this.#latest.get(event.camera_id)?.ts ?? null;
    if (before === null || event.ts > before) this.#latest.set(event.camera_id, { ts: event.ts, before });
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
    if (entry && (group.track !== null || event.ts - entry.last <= GAP || this.#isNext(entry, event))) {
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

  // Without a tracker: seen in the check just before this one.
  #isNext(entry, event) {
    return this.skipsFrames && entry.last === this.#latest.get(event.camera_id).before;
  }

  // Between two checks, what the last one saw counts as in view. Late by half: the next one is missing.
  #inView(entry, now) {
    const age = now - entry.heard;
    if (age < GAP * 1000) return true;
    const { ts, before } = this.#latest.get(entry.camera);
    return this.skipsFrames && entry.last === ts && before !== null && age < (ts - before) * 1500;
  }

  // The entry of a followed object of the current run, or null.
  entryOf(camera, track) {
    return this.#entries.get(`${this.#run}|${camera}|#${track}`) ?? null;
  }

  // Map has no rename that keeps the order, so build it again. This is rare.
  #rekey(from, to) {
    this.#entries = new Map([...this.#entries].map(([key, entry]) => [key === from ? to : key, entry]));
  }

  // Track numbers begin again with every start of a pipeline.
  newRun() {
    this.#run += 1;
    this.#latest.clear();
  }

  // Newest first. `live` says whether events arrive now: without them nothing counts as in view.
  rows({ camera = null, name = null, min = 0, live = true, now = Date.now() } = {}) {
    const rows = [];
    for (const entry of this.#entries.values()) {
      if (camera !== null && entry.camera !== camera) continue;
      if (name !== null && entry.class !== name) continue;
      if (entry.score < min) continue;
      rows.push({ ...entry, inView: live && entry.run === this.#run && this.#inView(entry, now) });
    }
    return rows.reverse();
  }
}
