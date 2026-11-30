import type { SessionMarker } from "./types";

export type MetricPoint = [seconds: number, value: number | null];
export type MetricChannel = {
  index: number; label: string; unit: string; points: MetricPoint[]; event_plot?: boolean;
};
export type MetricStream = {
  uid: string; name: string; type: string; nominal_srate: number; channels: MetricChannel[];
  input_window_seconds?: number;
  raw_input_channels?: MetricChannel[];
};
export type SessionMetrics = { duration_seconds: number; streams: MetricStream[]; markers: SessionMarker[] };
export type TimelinePosition = { duration: number; time: number; seek: (seconds: number) => void };
export type TrackInsertion = "before" | "after";
export const COMPACT_TRACK_HEIGHT = 38;
export const MAX_TRACK_HEIGHT = 320;

export function clampTrackHeight(height: number) {
  return Math.min(MAX_TRACK_HEIGHT, Math.max(COMPACT_TRACK_HEIGHT, Math.round(height)));
}

export function moveTimelineTrack(order: string[], track: string, target: string, insertion: TrackInsertion) {
  if (track === target || !order.includes(track) || !order.includes(target)) return order;
  const next = order.filter((id) => id !== track);
  next.splice(next.indexOf(target) + (insertion === "after" ? 1 : 0), 0, track);
  return next;
}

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

export function phaseIntervals(markers: SessionMarker[], phase: string) {
  const intervals: [number, number][] = [];
  let start: number | undefined;
  for (const marker of markers) {
    if (marker.label === `${phase}_start`) start = marker.seconds;
    if (marker.label === `${phase}_end` && start !== undefined) {
      if (marker.seconds > start) intervals.push([start, marker.seconds]);
      start = undefined;
    }
  }
  return intervals;
}

export function eventPlot(points: MetricPoint[], start: number, end: number) {
  const first = pointIndex(points, start);
  let max = 0;
  for (let index = first; index < points.length && points[index][0] <= end; index++) {
    max = Math.max(max, points[index][1] ?? 0);
  }
  max ||= 1;
  const y = (value: number) => 90 - value / max * 80;
  let eventCount = 0;
  let path = "";
  for (let index = first; index < points.length && points[index][0] <= end; index++) {
    const [time, value] = points[index];
    if (value === null) continue;
    const x = (time - start) / (end - start) * 1000;
    path += `M${x.toFixed(2)} 90V${y(value).toFixed(2)}`;
    eventCount++;
  }
  return { path, min: 0, max, peak: undefined, y, eventCount };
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
