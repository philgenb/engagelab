import { useEffect, useMemo, useState } from "react";
import type { MouseEvent, PointerEvent } from "react";
import { ChevronLeft, ChevronRight, LoaderCircle, TriangleAlert } from "lucide-react";
import { request } from "./api";
import { EmptyState } from "./components";
import { markerLabel } from "./ExperimentMarkers";
import { RawInputEvents } from "./RawInputEvents";
import { formatTimelineTime, metricPlot, nearestReading, timelineWindow } from "./metricTimeline";
import type { MetricChannel, MetricStream, SessionMetrics, TimelinePosition } from "./metricTimeline";

const colors = ["#7edacd", "#91b8f5", "#d4b2ed", "#edc17e", "#f4a199"];
const number = new Intl.NumberFormat("en", { maximumFractionDigits: 3 });
const channelLabels: Record<string, string> = {
  bpm: "Heart rate",
  keys: "Key presses",
  clicks: "Mouse clicks",
  mouse_distance_px: "Mouse distance",
  audio_rms: "Audio RMS",
};

function channelLabel(label: string) {
  return channelLabels[label] ?? label.replaceAll("_", " ").replace(/^./, (first) => first.toUpperCase());
}

function formatValue(value: number) {
  return value !== 0 && Math.abs(value) < 0.001 ? value.toExponential(1) : number.format(value);
}

function Track({ channel, rate, color, start, end, time, hover, onHover, seek }: {
  channel: MetricChannel; rate: number; color: string;
  start: number; end: number; time: number; hover: number | null;
  onHover: (seconds: number | null) => void; seek: (seconds: number) => void;
}) {
  const plot = useMemo(() => metricPlot(channel.points, start, end), [channel.points, start, end]);
  const label = channelLabel(channel.label);
  const position = (seconds: number) => (seconds - start) / (end - start) * 100;
  const nearest = nearestReading(channel.points, hover ?? time, rate);
  const reading = nearest?.[1];
  const peak = plot.peak;
  const hasScale = Number.isFinite(plot.max);
  const pointTime = (event: MouseEvent<HTMLDivElement> | PointerEvent<HTMLDivElement>) => {
    const rect = event.currentTarget.getBoundingClientRect();
    return start + Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width)) * (end - start);
  };
  return <div className="metric-track">
    <div className="metric-track-header">
      <div className="metric-track-name"><span className="metric-swatch" style={{ background: color }} />
        <h3>{label}</h3>{channel.unit && <small>{channel.unit}</small>}</div>
      <div className="metric-track-values">
        <span className="mono metric-reading" title="Sample nearest to the cursor">
          {reading != null ? formatValue(reading) : "No sample"}
        </span>
        {peak && <button className="metric-peak mono" type="button"
          aria-label={`Jump to ${label} peak at ${formatTimelineTime(peak[0], 1)}`}
          onClick={() => { onHover(null); seek(peak[0]); }}>
          Peak {formatValue(peak[1])} <span>{formatTimelineTime(peak[0], 1)}</span>
        </button>}
      </div>
    </div>
    <div className="timeline-grid">
      <div className={`metric-scale mono${plot.min === plot.max ? " metric-scale-flat" : ""}`} aria-hidden="true">
        {hasScale && <><span>{formatValue(plot.max)}</span>
          {plot.min !== plot.max && <span>{formatValue(plot.min)}</span>}</>}
      </div>
      <div className="metric-plot" data-metric={channel.label}
        onPointerMove={(event) => onHover(pointTime(event))}
        onPointerLeave={() => onHover(null)}
        onClick={(event) => seek(pointTime(event))}>
        <svg viewBox="0 0 1000 100" preserveAspectRatio="none" role="img" aria-label={`${label} over time`}>
          <path d={plot.path} stroke={color} fill="none" strokeWidth="1.7" strokeLinecap="round"
            strokeLinejoin="round" vectorEffect="non-scaling-stroke" />
        </svg>
        <span className="timeline-cursor" style={{ left: `${position(time)}%` }} />
        {hover != null && <span className="timeline-probe" style={{ left: `${position(hover)}%` }} />}
        {nearest && reading != null && hasScale && nearest[0] >= start && nearest[0] <= end &&
          <span className="metric-point" style={{ left: `${position(nearest[0])}%`, top: `${plot.y(reading)}%`, background: color }} />}
      </div>
    </div>
  </div>;
}

function Timeline({ streams, duration, time, seek }: TimelinePosition & { streams: MetricStream[] }) {
  const [zoom, setZoom] = useState(0);
  const [hidden, setHidden] = useState<string[]>([]);
  const [hover, setHover] = useState<number | null>(null);
  const { start, end } = timelineWindow(duration, time, zoom);
  const jumpWindow = (direction: number) => {
    setHover(null);
    const width = end - start;
    const next = direction < 0 ? Math.ceil(start / width) - 1 : Math.floor(start / width) + 1;
    seek(Math.max(0, Math.min(duration, next * width)));
  };
  const hiddenCount = streams.filter((stream) => hidden.includes(stream.uid)).length;
  return <div className="metric-timeline">
    <div className="analysis-heading">
      <div><h2>Metrics</h2><p>Select a point on a chart to jump there.</p></div>
      <output className="analysis-time mono" aria-live="off" aria-label={hover == null ? "Session time" : "Hovered time"}>
        {formatTimelineTime(hover ?? time, 2)}
      </output>
    </div>
    <div className="analysis-toolbar">
      <div className="metric-filters" role="group" aria-label="Visible data sources">
        {streams.map((stream) => <label key={stream.uid}>
          <input type="checkbox" checked={!hidden.includes(stream.uid)} onChange={(event) => {
            setHover(null);
            setHidden(event.target.checked ? hidden.filter((uid) => uid !== stream.uid) : [...hidden, stream.uid]);
          }} />{stream.name}
        </label>)}
      </div>
      <div className="timeline-zoom">
        <button className="icon-button" type="button" aria-label="Previous time window"
          disabled={!zoom || start === 0} onClick={() => jumpWindow(-1)}><ChevronLeft size={16} /></button>
        <select aria-label="Timeline zoom" value={zoom} onChange={(event) => {
          setHover(null); setZoom(Number(event.target.value));
        }}>
          <option value={0}>Full session</option>
          {[60, 30, 10, 5, 2].filter((seconds) => seconds < duration).map((seconds) =>
            <option key={seconds} value={seconds}>{seconds} s window</option>)}
        </select>
        <button className="icon-button" type="button" aria-label="Next time window"
          disabled={!zoom || end === duration} onClick={() => jumpWindow(1)}><ChevronRight size={16} /></button>
      </div>
    </div>
    {hiddenCount === streams.length ? <EmptyState title="All sources hidden" description="Select a data source to show its charts." />
      : <>
        <div className="timeline-grid" aria-hidden="true"><span />
          <div className="timeline-ruler mono">{[0, 0.25, 0.5, 0.75, 1].map((fraction) =>
            <span key={fraction} style={{ left: `${fraction * 100}%` }}>
              {formatTimelineTime(start + fraction * (end - start), end - start < 6 ? 1 : 0)}
            </span>)}</div>
        </div>
        {streams.map((stream, index) => hidden.includes(stream.uid) ? null :
          <section className="metric-source" key={stream.uid} aria-label={stream.name}>
            {streams.length > 1 && <h3 className="metric-source-name">{stream.name}</h3>}
            {stream.channels.map((channel) => <Track key={channel.index} channel={channel} rate={stream.nominal_srate}
              color={colors[(index + channel.index) % colors.length]} start={start} end={end} time={time}
              hover={hover} onHover={setHover} seek={seek} />)}
          </section>)}
      </>}
  </div>;
}

export function AnalysisTimeline({ sessionId, position }: { sessionId: string; position: TimelinePosition }) {
  const [metrics, setMetrics] = useState<SessionMetrics | null>(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [windowSeconds, setWindowSeconds] = useState<number>();
  const [showRawInput, setShowRawInput] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    setError("");
    const query = windowSeconds === undefined ? "" : `?input_window_seconds=${windowSeconds}`;
    void request<SessionMetrics>(`/sessions/${encodeURIComponent(sessionId)}/metrics${query}`, { signal: controller.signal })
      .then((data) => { if (!controller.signal.aborted) setMetrics(data); })
      .catch((failure: unknown) => {
        if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : "Could not load recorded metrics.");
      });
    return () => controller.abort();
  }, [sessionId, attempt, windowSeconds]);
  if (error) return <div className="alert analysis-status" role="alert"><TriangleAlert size={16} />
    <span>{error}</span><button className="text-button" onClick={() => setAttempt((value) => value + 1)}>Retry metrics</button></div>;
  if (!metrics) return <div className="analysis-status loading-state" role="status"><LoaderCircle className="spin" />Loading recorded metrics…</div>;
  const inputStreams = metrics.streams.filter((stream) => stream.input_window_seconds !== undefined);
  const savedWindow = inputStreams[0]?.input_window_seconds;
  const visibleStreams = showRawInput
    ? metrics.streams.filter((stream) => stream.input_window_seconds === undefined)
    : metrics.streams;
  if (!metrics.streams.length && !metrics.markers.length) return <EmptyState title="No recorded metrics"
    description="Record a source with numeric measurements, such as Input Activity, to see it here." />;
  return <div className="analysis-data">
    {!!metrics.markers.length && <section className="analysis-options">
      <h2>Session markers</h2>
      <div className="experiment-markers">
        {metrics.markers.map((marker, index) => <button className="button button-secondary button-small"
          key={index} type="button" onClick={() => position.seek(marker.seconds)}>
          {markerLabel(marker.label)} <span className="mono">{formatTimelineTime(marker.seconds, 1)}</span>
        </button>)}
      </div>
    </section>}
    {!!inputStreams.length && <div className="analysis-options input-display">
      <h2>Input Activity</h2>
      <div className="input-display-options" role="group" aria-label="Input Activity display">
        <button type="button" className="button button-small" aria-pressed={!showRawInput}
          onClick={() => setShowRawInput(false)}>Window totals</button>
        <button type="button" className="button button-small" aria-pressed={showRawInput}
          onClick={() => setShowRawInput(true)}>Raw events</button>
      </div>
    </div>}
    {showRawInput && !!inputStreams.length &&
      <RawInputEvents sessionId={sessionId} streams={inputStreams} position={position} />}
    {!showRawInput && savedWindow !== undefined && <form className="analysis-options input-window" onSubmit={(event) => {
      event.preventDefault();
      setWindowSeconds(Number(new FormData(event.currentTarget).get("input-window")));
    }}>
      <label>Sum input events every
        <input name="input-window" type="number" defaultValue={savedWindow} min={0.1} max={3600}
          step="any" required /> seconds
      </label>
      <button type="submit" className="button button-secondary button-small">Apply</button>
    </form>}
    {!!visibleStreams.length && metrics.duration_seconds > 0 &&
      <Timeline streams={visibleStreams} {...position} duration={metrics.duration_seconds} />}
  </div>;
}
