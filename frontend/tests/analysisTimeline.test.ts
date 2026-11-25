import assert from "node:assert/strict";
import test from "node:test";
import { formatTimelineTime, metricPlot, nearestReading, timelineWindow } from "../src/metricTimeline.ts";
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
