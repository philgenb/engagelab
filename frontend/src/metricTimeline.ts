import type { SessionMarker } from "./types";

export type MetricPoint = [seconds: number, value: number | null];
export type MetricChannel = { index: number; label: string; unit: string; points: MetricPoint[] };
export type MetricStream = {
  uid: string; name: string; type: string; nominal_srate: number; channels: MetricChannel[];
  input_window_seconds?: number;
};
export type SessionMetrics = { duration_seconds: number; streams: MetricStream[]; markers: SessionMarker[] };
export type TimelinePosition = { duration: number; time: number; seek: (seconds: number) => void };

export function formatTimelineTime(seconds: number, decimals = 0) {
  const scale = 10 ** decimals;
  const ticks = Math.round(Math.max(0, seconds) * scale);
  const minutes = Math.floor(ticks / scale / 60).toString().padStart(2, "0");
  const remainder = ((ticks / scale) % 60).toFixed(decimals).padStart(decimals ? 3 + decimals : 2, "0");
  return `${minutes}:${remainder}`;
}

export function timelineWindow(duration: number, time: number, zoomSeconds: number) {
  const width = zoomSeconds ? Math.min(duration, zoomSeconds) : duration;
  if (width <= 0) return { start: 0, end: 0 };
  const start = Math.min(Math.floor(time / width) * width, duration - width);
  return { start, end: start + width };
}

export function pointIndex(points: MetricPoint[], time: number) {
  let low = 0;
  let high = points.length;
  while (low < high) {
    const middle = Math.floor((low + high) / 2);
    if (points[middle][0] < time) low = middle + 1; else high = middle;
  }
  return low;
}

export function nearestReading(points: MetricPoint[], time: number, rate: number) {
  const index = pointIndex(points, time);
  const left = points[index - 1];
  const right = points[index];
  const validLeft = left?.[1] != null;
  const validRight = right?.[1] != null;
  if (validLeft && validRight) {
    return time - left[0] <= right[0] - time ? left : right;
  }
  const point = validLeft ? left : validRight ? right : undefined;
  return point && Math.abs(point[0] - time) <= (rate > 0 ? 1 / rate : 0.25) ? point : undefined;
}

export function metricPlot(points: MetricPoint[], start: number, end: number) {
  const from = pointIndex(points, start);
  const to = pointIndex(points, end);
  const visible = points.slice(Math.max(0, from - 1), to + 1);
  let peak: [number, number] | undefined;
  let min = Infinity;
  let max = -Infinity;
  for (const [time, value] of visible) {
    if (value === null || time < start || time > end) continue;
    if (value > max) peak = [time, value];
    min = Math.min(min, value);
    max = Math.max(max, value);
  }
  // Adjacent points keep lines continuous when a zoom window cuts through a segment.
  if (!peak) {
    for (const [, value] of visible) {
      if (value === null) continue;
      min = Math.min(min, value);
      max = Math.max(max, value);
    }
  }
  const span = end - start;
  const x = (time: number) => (time - start) / span * 1000;
  const y = (value: number) => max === min ? 50 : 90 - (value - min) / (max - min) * 80;
  let path = "";
  let connected = false;
  for (const [time, value] of visible) {
    if (value === null) { connected = false; continue; }
    const left = x(time);
    const height = y(value);
    const point = `${left.toFixed(2)} ${height.toFixed(2)}`;
    path += connected ? `L${point}` : `M${point}h.01`;
    connected = true;
  }
  return { path, min, max, peak, y };
}
