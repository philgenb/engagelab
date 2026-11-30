import assert from "node:assert/strict";
import test from "node:test";
import {
  clampTrackHeight, COMPACT_TRACK_HEIGHT, eventPlot, formatTimelineTime, MAX_TRACK_HEIGHT,
  metricPlot, moveTimelineTrack, nearestReading, phaseIntervals, timelineWindow,
} from "../src/metricTimeline.ts";
import type { MetricPoint } from "../src/metricTimeline.ts";

test("zoom follows the shared cursor and stays within the session", () => {
  assert.deepEqual(timelineWindow(75, 39, 30), { start: 30, end: 60 });
  assert.deepEqual(timelineWindow(75, 64, 30), { start: 45, end: 75 });
  assert.deepEqual(timelineWindow(75, 64, 0), { start: 0, end: 75 });
  assert.equal(formatTimelineTime(59.999, 2), "01:00.00");
});

test("gaps break the chart and do not produce a value at the cursor", () => {
  const points: MetricPoint[] = [[1, 2], [2, 9], [4, null], [6, 2], [7, 3]];
  const plot = metricPlot(points, 0, 7);
  assert.deepEqual(plot.peak, [2, 9]);
  assert.equal(plot.path.match(/M/g)?.length, 2);
  assert.equal(nearestReading(points, 4, 1), undefined);
  assert.deepEqual(nearestReading(points, 1.8, 1), [2, 9]);
});

test("key presses inside the viewport stay separate even within the same second", () => {
  const points: MetricPoint[] = [[1.25, 1], [1.75, 1], [2.25, 1]];
  const plot = eventPlot(points, 1, 2);
  assert.equal(plot.eventCount, 2);
  assert.equal(plot.path, "M250.00 90V10.00M750.00 90V10.00");
  assert.equal(eventPlot(points, 3, 4).eventCount, 0);
});

test("pointer movements scale to the distance of each event in the viewport", () => {
  const plot = eventPlot([[0.1, 100], [1.25, 2.5], [1.75, 5]], 1, 2);
  assert.equal(plot.max, 5);
  assert.equal(plot.eventCount, 2);
  assert.equal(plot.path, "M250.00 90V50.00M750.00 90V10.00");
});

test("phase shading uses only paired start and end markers", () => {
  const markers = [
    { label: "game_end", seconds: 2 },
    { label: "baseline_start", seconds: 3 },
    { label: "baseline_end", seconds: 5 },
    { label: "game_start", seconds: 5.5 },
    { label: "game_end", seconds: 8 },
    { label: "game_start", seconds: 9 },
  ];
  assert.deepEqual(phaseIntervals(markers, "baseline"), [[3, 5]]);
  assert.deepEqual(phaseIntervals(markers, "game"), [[5.5, 8]]);
});

test("reordering a visible track preserves tracks hidden by filters", () => {
  const order = ["keys", "raw", "clicks", "heart", "speed"];
  assert.deepEqual(moveTimelineTrack(order, "heart", "keys", "before"), ["heart", "keys", "raw", "clicks", "speed"]);
  assert.deepEqual(moveTimelineTrack(order, "keys", "heart", "after"), ["raw", "clicks", "heart", "keys", "speed"]);
  assert.equal(moveTimelineTrack(order, "keys", "keys", "before"), order);
  assert.equal(moveTimelineTrack(order, "keys", "missing", "after"), order);
});

test("track resizing stays between compact height and the maximum", () => {
  assert.equal(clampTrackHeight(-20), COMPACT_TRACK_HEIGHT);
  assert.equal(clampTrackHeight(100.6), 101);
  assert.equal(clampTrackHeight(900), MAX_TRACK_HEIGHT);
});
