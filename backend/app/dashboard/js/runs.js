// Notices when a pipeline begins a new run. Track numbers begin again with it, so what was seen in
// two runs must not be mixed.
export class Runs {
  #startedAt = null; // of the last run that was seen running
  #begun = false; // a new run was noticed, and its start time is not known yet

  // The event connection was closed because a new run begins.
  begin() {
    this.#begun = true;
  }

  // Whether this state of the pipeline shows a run that was not noticed before.
  update({ state, started_at: startedAt }) {
    if (state === "STARTING") {
      const isNew = !this.#begun;
      this.#begun = true;
      return isNew;
    }
    if (state !== "RUNNING") {
      this.#begun = false;
      return false;
    }
    if (startedAt === this.#startedAt) return false;
    const isNew = !this.#begun && this.#startedAt !== null;
    this.#startedAt = startedAt;
    this.#begun = false;
    return isNew;
  }
}
