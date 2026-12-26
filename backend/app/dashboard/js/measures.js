import { duration, number } from "./format.js";

// What a pipeline measures now, as names and values. Dashes when there is nothing current.
export function measures(now) {
  const speeds = Object.values(now?.fps_per_camera ?? {});
  const time = now?.avg_inference_latency_ms;
  return [
    ["Running for", duration(now?.pipeline_uptime_seconds ?? NaN)],
    ["Pictures checked per second", speeds.length > 0 ? number(speeds.reduce((a, b) => a + b, 0), 1) : "–"],
    ["Time to detect", Number.isFinite(time) ? `${number(time)} ms` : "–"],
    ["Pictures skipped", number(now?.frames_dropped ?? NaN)],
  ];
}
