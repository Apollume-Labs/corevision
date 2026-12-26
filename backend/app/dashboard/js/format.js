const two = (n) => String(n).padStart(2, "0");

export function duration(seconds) {
  if (!Number.isFinite(seconds) || seconds < 0) return "–";
  const s = Math.floor(seconds);
  if (s < 60) return `${s} s`;
  if (s < 3600) return `${Math.floor(s / 60)} min ${two(s % 60)} s`;
  const hours = Math.floor(s / 3600);
  if (hours < 48) return `${hours} h ${two(Math.floor((s % 3600) / 60))} min`;
  return `${Math.floor(hours / 24)} days ${hours % 24} h`;
}

export function clock(ms) {
  const d = new Date(ms);
  return Number.isNaN(d.getTime()) ? "–" : `${two(d.getHours())}:${two(d.getMinutes())}:${two(d.getSeconds())}`;
}

export function moment(value, now = Date.now()) {
  const ms = typeof value === "number" ? value : Date.parse(value ?? "");
  if (!Number.isFinite(ms)) return "never";
  const same = new Date(ms).toDateString() === new Date(now).toDateString();
  if (same) return `today at ${clock(ms)}`;
  return new Date(ms).toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric" });
}

export const count = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
export const number = (n, digits = 0) => (Number.isFinite(n) ? n.toFixed(digits) : "–");
export const percent = (score) => (Number.isFinite(score) ? `${Math.round(score * 100)}%` : "–");
export const capital = (text) => text.charAt(0).toUpperCase() + text.slice(1);
