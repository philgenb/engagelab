import { useEffect, useId, useMemo, useRef, useState } from "react";
import type { CSSProperties, HTMLAttributes, PointerEvent, ReactNode } from "react";
import { createPortal } from "react-dom";
import { ChevronLeft, ChevronRight, Eye, EyeOff, GripVertical, LoaderCircle, TriangleAlert } from "lucide-react";
import { request } from "./api";
import { EmptyState } from "./components";
import { isPhaseMarker, markerLabel } from "./ExperimentMarkers";
import {
  clampTrackHeight, COMPACT_TRACK_HEIGHT, eventPlot, formatTimelineTime, MAX_TRACK_HEIGHT,
  metricPlot, moveTimelineTrack, nearestReading, phaseIntervals, timelineWindow,
} from "./metricTimeline";
import type { MetricChannel, MetricStream, SessionMetrics, TimelinePosition, TrackInsertion } from "./metricTimeline";
import type { SessionMarker } from "./types";

const colors = ["#7edacd", "#91b8f5", "#d4b2ed", "#edc17e", "#f4a199"];
const number = new Intl.NumberFormat("en", { maximumFractionDigits: 3 });
const channelLabels: Record<string, string> = {
  bpm: "Heart rate",
  keys: "Key presses",
  clicks: "Mouse clicks",
  mouse_distance_px: "Mouse distance",
  audio_rms: "Audio RMS",
};
const phases = [
  { key: "baseline", title: "Baseline" },
  { key: "game", title: "Game" },
  { key: "questionnaire", title: "Survey" },
  { key: "custom", title: "Custom" },
];

function channelLabel(label: string) {
  return channelLabels[label] ?? label.replaceAll("_", " ").replace(/^./, (first) => first.toUpperCase());
}

function formatValue(value: number) {
  return value !== 0 && Math.abs(value) < 0.001 ? value.toExponential(1) : number.format(value);
}

function timelinePointerTime(event: PointerEvent<HTMLDivElement>, start: number, end: number) {
  const { currentTarget, clientX } = event;
  const left = currentTarget.getBoundingClientRect().left + currentTarget.clientLeft;
  const ratio = (clientX - left) / Math.max(1, currentTarget.clientWidth);
  return start + Math.max(0, Math.min(1, ratio)) * (end - start);
}

type TimelineSurface = Pick<HTMLAttributes<HTMLDivElement>, "onPointerDown" | "onPointerMove" |
  "onPointerUp" | "onPointerCancel" | "onLostPointerCapture" | "onPointerLeave">;
type ScrubHandlers = (options?: {
  preview?: boolean;
  snap?: (seconds: number, tolerance: number) => number;
}) => TimelineSurface;

function LabelTrack({ phase, title, events, heading, start, end, time, hover, seek, scrubHandlers }: {
  phase: string; title: string; events: SessionMarker[]; heading: boolean; start: number; end: number;
  time: number; hover: number | null; seek: (seconds: number) => void; scrubHandlers: ScrubHandlers;
}) {
  const position = (seconds: number) => (seconds - start) / (end - start) * 100;
  const intervals = phase === "custom" ? [] : phaseIntervals(events, phase);
  return <div className={`timeline-grid phase-track phase-${phase}`} aria-label={`${title} markers`}>
    {heading && <h3 className="session-label-heading">Session labels</h3>}
    <span className="phase-name">{title}</span>
    <div className="phase-ribbon" {...scrubHandlers({ preview: true })}>
      {intervals.map(([from, to], index) => from < end && to > start &&
        <span key={index} className="phase-interval" aria-hidden="true"
          style={{ left: `${position(Math.max(start, from))}%`, right: `${100 - position(Math.min(end, to))}%` }} />)}
      <span className="timeline-cursor" style={{ left: `${position(time)}%` }} aria-hidden="true" />
      {hover != null && <span className="timeline-probe" style={{ left: `${position(hover)}%` }} aria-hidden="true" />}
      {events.filter((marker) => marker.seconds >= start && marker.seconds <= end).map((marker, index) => {
        const label = `${markerLabel(marker.label)} at ${formatTimelineTime(marker.seconds, 2)}`;
        const left = position(marker.seconds);
        return <button key={index} type="button" className="phase-marker" aria-label={`Jump to ${label}`}
          data-marker-time={marker.seconds}
          style={{ left: `${left}%` }} onClick={(event) => {
            if (event.detail === 0) seek(marker.seconds);
          }}>
          <span className="phase-marker-tooltip" aria-hidden="true" data-align={left <= 25 ? "start" : left >= 60 ? "end" : undefined}>
            {label}
          </span>
        </button>;
      })}
    </div>
  </div>;
}

function Track({ channel, source, handle, rate, color, height, onResize, start, end, time, hover, onHover, seek, scrubHandlers }: {
  channel: MetricChannel; source?: string; handle?: ReactNode; rate: number; color: string;
  height: number; onResize: (height: number) => void;
  start: number; end: number; time: number; hover: number | null;
  onHover: (seconds: number | null) => void; seek: (seconds: number) => void; scrubHandlers: ScrubHandlers;
}) {
  const plot = useMemo(() => channel.event_plot
    ? eventPlot(channel.points, start, end)
    : metricPlot(channel.points, start, end),
  [channel.event_plot, channel.points, start, end]);
  const label = channelLabel(channel.label);
  const resize = useRef<{ pointerId: number; startY: number; height: number } | null>(null);
  const [draftHeight, setDraftHeight] = useState<number>();
  const plotHeight = draftHeight ?? height;
  const clearResize = (event: PointerEvent<HTMLDivElement>) => {
    if (resize.current?.pointerId !== event.pointerId) return;
    resize.current = null;
    setDraftHeight(undefined);
  };
  const position = (seconds: number) => (seconds - start) / (end - start) * 100;
  const nearest = channel.event_plot ? undefined : nearestReading(channel.points, hover ?? time, rate);
  const reading = nearest?.[1];
  const peak = plot.peak;
  const hasScale = Number.isFinite(plot.max);
  const snapToEvent = (seconds: number, tolerance: number) => {
    const point = nearestReading(channel.points, seconds, 0);
    return point && point[0] >= start && point[0] <= end && Math.abs(point[0] - seconds) <= tolerance
      ? point[0] : seconds;
  };
  return <div className="timeline-grid metric-track" style={{ "--metric-plot-height": `${plotHeight}px` } as CSSProperties}>
    <div className="metric-track-label">
      {handle}
      <div className="metric-track-details">
        <div className="metric-track-name"><span className="metric-swatch" style={{ background: color }} />
          <h3 title={label}>{label}</h3>{channel.unit && <small title={channel.unit}>{channel.unit}</small>}</div>
        {source && <div className="metric-track-source" title={source}>{source}</div>}
        <div className="metric-track-values">
          <span className="mono metric-reading" title={channel.event_plot ? undefined : "Sample nearest to the cursor"}>
            {"eventCount" in plot ? `${plot.eventCount} in view` : reading != null ? formatValue(reading) : "No sample"}
          </span>
          {peak && <button className="metric-peak mono" type="button"
            aria-label={`Jump to ${label} peak at ${formatTimelineTime(peak[0], 1)}`}
            title={`Jump to peak at ${formatTimelineTime(peak[0], 1)}`}
            onClick={() => { onHover(null); seek(peak[0]); }}>Peak {formatValue(peak[1])}</button>}
        </div>
      </div>
    </div>
    <div className={`metric-scale mono${plot.min === plot.max ? " metric-scale-flat" : ""}`} aria-hidden="true">
      {hasScale && <><span>{formatValue(plot.max)}</span>
        {plot.min !== plot.max && <span>{formatValue(plot.min)}</span>}</>}
    </div>
    <div className="metric-plot" data-metric={channel.label}
      {...scrubHandlers({ preview: true, snap: channel.event_plot ? snapToEvent : undefined })}>
      <svg viewBox="0 0 1000 100" preserveAspectRatio="none" role="img" aria-label={`${label} over time`}>
        <path d={plot.path} stroke={color} fill="none" strokeWidth="1.7" strokeLinecap="round"
          strokeLinejoin="round" vectorEffect="non-scaling-stroke" />
      </svg>
      <span className="timeline-cursor" style={{ left: `${position(time)}%` }} />
      {hover != null && <span className="timeline-probe" style={{ left: `${position(hover)}%` }} />}
      {nearest && reading != null && hasScale && nearest[0] >= start && nearest[0] <= end &&
        <span className="metric-point" style={{ left: `${position(nearest[0])}%`, top: `${plot.y(reading)}%`, background: color }} />}
    </div>
    <div className="metric-height-grip" role="slider" tabIndex={0}
      aria-label={`Height of ${label}${source ? ` (${source})` : ""}`} aria-orientation="vertical"
      aria-valuemin={COMPACT_TRACK_HEIGHT} aria-valuemax={MAX_TRACK_HEIGHT} aria-valuenow={plotHeight}
      aria-valuetext={`${plotHeight} pixels`} title="Drag to resize or double-click to reset"
      onPointerDown={(event) => {
        if (!event.isPrimary || event.button !== 0) return;
        resize.current = { pointerId: event.pointerId, startY: event.pageY, height };
        event.currentTarget.setPointerCapture(event.pointerId);
        onHover(null);
      }} onPointerMove={(event) => {
        const current = resize.current;
        if (current?.pointerId === event.pointerId) {
          setDraftHeight(clampTrackHeight(current.height + event.pageY - current.startY));
        }
      }} onPointerUp={(event) => {
        const current = resize.current;
        if (current?.pointerId !== event.pointerId) return;
        onResize(clampTrackHeight(current.height + event.pageY - current.startY));
        clearResize(event);
      }} onPointerCancel={clearResize} onLostPointerCapture={clearResize}
      onDoubleClick={() => onResize(COMPACT_TRACK_HEIGHT)}
      onKeyDown={(event) => {
        let next: number;
        switch (event.key) {
          case "ArrowUp": next = height + 12; break;
          case "ArrowDown": next = height - 12; break;
          case "Home": next = COMPACT_TRACK_HEIGHT; break;
          case "End": next = MAX_TRACK_HEIGHT; break;
          default: return;
        }
        event.preventDefault();
        onResize(clampTrackHeight(next));
      }} />
  </div>;
}

type TrackDrop = { target: string; insertion: TrackInsertion };

function readTrackOrder(key: string): string[] {
  try {
    const saved: unknown = JSON.parse(localStorage.getItem(key) ?? "[]");
    if (Array.isArray(saved)) return [...new Set(saved.filter((id): id is string => typeof id === "string"))];
  } catch { /* The default order works without storage. */ }
  return [];
}

function readTrackHeights(key: string): Record<string, number> {
  try {
    const saved: unknown = JSON.parse(localStorage.getItem(key) ?? "{}");
    if (saved && typeof saved === "object" && !Array.isArray(saved)) {
      return Object.fromEntries(Object.entries(saved).flatMap(([id, height]) =>
        typeof height === "number" && Number.isFinite(height) ? [[id, clampTrackHeight(height)]] : []));
    }
  } catch { /* The compact height works without storage. */ }
  return {};
}

function Timeline({ sessionId, streams, markers, start, end, hidden, hover, onHover, time, seek, onScrub, trackControlsHost }: Pick<TimelinePosition, "time" | "seek"> & {
  sessionId: string; streams: MetricStream[]; markers: SessionMarker[]; start: number; end: number;
  hidden: string[]; hover: number | null; onHover: (seconds: number | null) => void; onScrub: (active: boolean) => void;
  trackControlsHost: HTMLDivElement | null;
}) {
  const storageKey = `engagelab.track-order.v1:${sessionId}`;
  const heightKey = `engagelab.track-heights.v1:${sessionId}`;
  const [savedOrder, setSavedOrder] = useState(() => readTrackOrder(storageKey));
  const [heights, setHeights] = useState(() => readTrackHeights(heightKey));
  const [hiddenTracks, setHiddenTracks] = useState<string[]>([]);
  const [visibilityPlacement, setVisibilityPlacement] = useState<"above" | "below" | null>(null);
  const [trackOptions, setTrackOptions] = useState<{ id: string; x: number; y: number } | null>(null);
  const [announcement, setAnnouncement] = useState("");
  const [drag, setDrag] = useState<{ id: string; drop: TrackDrop | null } | null>(null);
  const visibilityButton = useRef<HTMLButtonElement>(null);
  const hideTrackButton = useRef<HTMLButtonElement>(null);
  const visibilityId = useId();
  const list = useRef<HTMLDivElement>(null);
  const gesture = useRef<{ id: string; pointerId: number; startY: number; active: boolean } | null>(null);
  const scrub = useRef<{ pointerId: number; x: number } | null>(null);
  useEffect(() => {
    if (!trackOptions) return;
    hideTrackButton.current?.focus({ preventScroll: true });
    const dismiss = () => setTrackOptions(null);
    const dismissOutside = (event: globalThis.PointerEvent) => {
      if (!hideTrackButton.current?.contains(event.target as Node)) dismiss();
    };
    document.addEventListener("pointerdown", dismissOutside);
    window.addEventListener("scroll", dismiss, true);
    window.addEventListener("resize", dismiss);
    return () => {
      document.removeEventListener("pointerdown", dismissOutside);
      window.removeEventListener("scroll", dismiss, true);
      window.removeEventListener("resize", dismiss);
    };
  }, [trackOptions]);
  const moveScrub = (event: PointerEvent<HTMLDivElement>) => {
    const current = scrub.current;
    if (current?.pointerId !== event.pointerId || current.x === event.clientX) return;
    current.x = event.clientX;
    seek(timelinePointerTime(event, start, end));
  };
  const endScrub = (event: PointerEvent<HTMLDivElement>) => {
    if (scrub.current?.pointerId !== event.pointerId) return;
    scrub.current = null;
    onScrub(false);
  };
  const scrubHandlers: ScrubHandlers = ({ preview = false, snap } = {}) => ({
    onPointerDown(event) {
      if (!event.isPrimary || event.button !== 0 || event.ctrlKey || scrub.current) return;
      event.currentTarget.setPointerCapture(event.pointerId);
      scrub.current = { pointerId: event.pointerId, x: event.clientX };
      onHover(null);
      onScrub(true);
      const markerTime = (event.target as Element).closest<HTMLElement>("[data-marker-time]")?.dataset.markerTime;
      const seconds = timelinePointerTime(event, start, end);
      const tolerance = 6 * (end - start) / Math.max(1, event.currentTarget.clientWidth);
      seek(markerTime === undefined ? snap?.(seconds, tolerance) ?? seconds : Number(markerTime));
    },
    onPointerMove(event) {
      if (scrub.current) moveScrub(event);
      else if (preview) onHover(timelinePointerTime(event, start, end));
    },
    onPointerUp(event) {
      moveScrub(event);
      endScrub(event);
    },
    onPointerCancel: endScrub,
    onLostPointerCapture: endScrub,
    onPointerLeave: preview ? () => onHover(null) : undefined,
  });
  const tracks = new Map(streams.flatMap((stream, index) => stream.channels.map((channel) => [
    JSON.stringify([stream.uid, channel.index]), { stream, channel, color: colors[(index + channel.index) % colors.length] },
  ] as const)));
  const known = new Set(savedOrder);
  const order = [...savedOrder, ...[...tracks.keys()].filter((id) => !known.has(id))];
  const available = order.flatMap((id) => {
    const track = tracks.get(id);
    return track && !hidden.includes(track.stream.uid) ? [{ id, ...track }] : [];
  });
  const hiddenIds = new Set(hiddenTracks);
  const visible = available.filter(({ id }) => !hiddenIds.has(id));
  const hiddenCount = available.length - visible.length;
  const contextTrack = trackOptions && tracks.get(trackOptions.id);
  const setTrackVisibility = (id: string, shown: boolean) => {
    onHover(null);
    setHiddenTracks((previous) => shown ? previous.filter((track) => track !== id) : [...previous, id]);
    const track = tracks.get(id);
    if (track) setAnnouncement(`${channelLabel(track.channel.label)} ${shown ? "shown" : "hidden"}.`);
  };
  const saveHeight = (id: string, height: number) => {
    if (height === (heights[id] ?? COMPACT_TRACK_HEIGHT)) return;
    const next = { ...heights, [id]: height };
    if (height === COMPACT_TRACK_HEIGHT) delete next[id];
    setHeights(next);
    try { localStorage.setItem(heightKey, JSON.stringify(next)); } catch { /* Keep the in-memory height. */ }
  };
  const move = (id: string, { target, insertion }: TrackDrop) => {
    const next = moveTimelineTrack(order, id, target, insertion);
    if (next.every((key, index) => key === order[index])) return;
    setSavedOrder(next);
    try { localStorage.setItem(storageKey, JSON.stringify(next)); } catch { /* Keep the in-memory order. */ }
    const preceding = new Set(next.slice(0, next.indexOf(id)));
    const position = visible.filter((track) => preceding.has(track.id)).length + 1;
    const track = tracks.get(id);
    if (track) setAnnouncement(`${channelLabel(track.channel.label)} moved to position ${position} of ${visible.length}.`);
  };
  const dropAt = (event: PointerEvent<HTMLButtonElement>, source: string): TrackDrop | null => {
    const row = document.elementFromPoint(event.clientX, event.clientY)?.closest<HTMLElement>("[data-track-id]");
    const target = row?.dataset.trackId;
    if (!row || !target || target === source || !list.current?.contains(row)) return null;
    const bounds = row.getBoundingClientRect();
    return { target, insertion: event.clientY < bounds.top + bounds.height / 2 ? "before" : "after" };
  };
  const beginDrag = (event: PointerEvent<HTMLButtonElement>, id: string) => {
    if (!event.isPrimary || event.button !== 0) return;
    gesture.current = { id, pointerId: event.pointerId, startY: event.clientY, active: false };
    event.currentTarget.setPointerCapture(event.pointerId);
  };
  const updateDrag = (event: PointerEvent<HTMLButtonElement>) => {
    const current = gesture.current;
    if (!current || current.pointerId !== event.pointerId) return;
    if (!current.active) {
      if (Math.abs(event.clientY - current.startY) < 5) return;
      current.active = true;
      onHover(null);
    }
    const drop = dropAt(event, current.id);
    setDrag((previous) => previous?.id === current.id && previous.drop?.target === drop?.target &&
      previous.drop?.insertion === drop?.insertion ? previous : { id: current.id, drop });
  };
  const clearGesture = (event: PointerEvent<HTMLButtonElement>) => {
    if (gesture.current?.pointerId !== event.pointerId) return;
    gesture.current = null;
    setDrag(null);
  };
  const finishDrag = (event: PointerEvent<HTMLButtonElement>) => {
    const current = gesture.current;
    if (current?.pointerId !== event.pointerId) return;
    const drop = current.active ? dropAt(event, current.id) : null;
    if (drop) move(current.id, drop);
    clearGesture(event);
  };
  const labelTracks = phases.map(({ key, title }) => ({ key, title, events: markers.filter(({ label }) => (
    key === "custom" ? !isPhaseMarker(label) : label === `${key}_start` || label === `${key}_end`
  )) })).filter(({ events }) => events.length > 0);
  return <div className="metric-timeline">
    <h2 className="sr-only">Timeline</h2>
    {trackControlsHost && available.length > 0 && createPortal(
      <div className="track-visibility" onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) setVisibilityPlacement(null);
      }} onKeyDown={(event) => {
        if (event.key !== "Escape" || !visibilityPlacement) return;
        event.preventDefault();
        visibilityButton.current?.focus();
        setVisibilityPlacement(null);
      }}>
        <button className="track-visibility-toggle" type="button" aria-expanded={visibilityPlacement !== null}
          aria-controls={visibilityId} ref={visibilityButton} onClick={(event) => {
            const bounds = event.currentTarget.getBoundingClientRect();
            const placement = bounds.top > window.innerHeight - bounds.bottom ? "above" : "below";
            setVisibilityPlacement((open) => open ? null : placement);
          }}>
          {hiddenCount ? <EyeOff size={14} aria-hidden="true" /> : <Eye size={14} aria-hidden="true" />}
          Tracks{hiddenCount > 0 && <span className="track-hidden-count">{hiddenCount} hidden</span>}
        </button>
        <div className="track-visibility-list" id={visibilityId} role="group" aria-label="Visible tracks"
          data-placement={visibilityPlacement} hidden={!visibilityPlacement}>
          {available.map(({ id, channel, stream }) => <label key={id} className="track-visibility-option">
            <input type="checkbox" checked={!hiddenIds.has(id)}
              onChange={(event) => setTrackVisibility(id, event.currentTarget.checked)} />
            <span>{channelLabel(channel.label)}{streams.length > 1 && <small>{stream.name}</small>}</span>
          </label>)}
          {hiddenCount > 0 && <button className="text-button track-show-all" type="button" onClick={() => {
            visibilityButton.current?.focus();
            setHiddenTracks([]);
            setVisibilityPlacement(null);
            setAnnouncement("All tracks shown.");
          }}>Show all tracks</button>}
        </div>
      </div>, trackControlsHost)}
    <div className="timeline-grid">
      <div className="timeline-ruler mono" aria-hidden="true" {...scrubHandlers()}>{[0, 0.25, 0.5, 0.75, 1].map((fraction) =>
        <span key={fraction} style={{ left: `${fraction * 100}%` }}>
          {formatTimelineTime(start + fraction * (end - start), end - start < 6 ? 1 : 0)}
        </span>)}</div>
    </div>
    {!!labelTracks.length && <div className="phase-tracks">
      {labelTracks.map(({ key, title, events }, index) => <LabelTrack key={key} phase={key} title={title}
        heading={index === 0} events={events} start={start} end={end} time={time} hover={hover} seek={seek} scrubHandlers={scrubHandlers} />)}
    </div>}
    <span className="sr-only" aria-live="polite">{announcement}</span>
    {!!tracks.size && (!visible.length
      ? available.length
        ? <p className="all-tracks-hidden">All tracks are hidden. Use Tracks to show them again.</p>
        : <EmptyState title="All sources hidden" description="Select a data source to show its charts." />
      : <div ref={list} className="metric-lanes">
        {visible.map(({ id, stream, channel, color }, index) => <div key={id} className="metric-lane" data-track-id={id}
          data-dragging={drag?.id === id ? "true" : undefined}
          data-drop={drag?.drop?.target === id ? drag.drop.insertion : undefined}
          onContextMenu={(event) => {
            event.preventDefault();
            setVisibilityPlacement(null);
            onHover(null);
            setTrackOptions({ id, x: event.clientX, y: event.clientY });
          }}>
          <Track channel={channel} source={streams.length > 1 ? stream.name : undefined} rate={stream.nominal_srate}
            height={heights[id] ?? COMPACT_TRACK_HEIGHT} onResize={(height) => saveHeight(id, height)}
            color={color} start={start} end={end} time={time} hover={hover} onHover={onHover} seek={seek} scrubHandlers={scrubHandlers}
            handle={visible.length > 1 && <button type="button" className="metric-grip"
              aria-label={`Reorder ${channelLabel(channel.label)} (${stream.name})`}
              aria-keyshortcuts="ArrowUp ArrowDown" title="Drag to reorder or use the arrow keys"
              onPointerDown={(event) => beginDrag(event, id)} onPointerMove={updateDrag} onPointerUp={finishDrag}
              onPointerCancel={clearGesture} onLostPointerCapture={clearGesture}
              onKeyDown={(event) => {
                if (event.key !== "ArrowUp" && event.key !== "ArrowDown") return;
                event.preventDefault();
                const up = event.key === "ArrowUp";
                const neighbor = visible[index + (up ? -1 : 1)];
                if (neighbor) {
                  const grip = event.currentTarget;
                  move(id, { target: neighbor.id, insertion: up ? "before" : "after" });
                  requestAnimationFrame(() => grip.focus());
                }
              }}><GripVertical size={16} aria-hidden="true" /></button>} />
        </div>)}
      </div>)}
    {trackOptions && contextTrack && <button className="track-context-action" type="button" ref={hideTrackButton}
      aria-label={`Hide track: ${channelLabel(contextTrack.channel.label)}`}
      style={{ "--track-menu-x": `${trackOptions.x}px`, "--track-menu-y": `${trackOptions.y}px` } as CSSProperties}
      onBlur={() => setTrackOptions(null)} onKeyDown={(event) => {
        if (event.key !== "Escape") return;
        event.preventDefault();
        visibilityButton.current?.focus({ preventScroll: true });
        setTrackOptions(null);
      }} onClick={() => {
        visibilityButton.current?.focus({ preventScroll: true });
        setTrackVisibility(trackOptions.id, false);
        setTrackOptions(null);
      }}>
      <EyeOff size={14} aria-hidden="true" /> Hide track
    </button>}
    <div className="timeline-footer">
      <output className="analysis-time mono" aria-live="off" aria-label={hover == null ? "Session time" : "Hovered time"}>
        {formatTimelineTime(hover ?? time, 2)}
      </output>
    </div>
  </div>;
}

export function useAnalysisTimeline(sessionId: string | undefined, position: TimelinePosition,
  trackControlsHost: HTMLDivElement | null, setScrubbing: (active: boolean) => void) {
  const [metrics, setMetrics] = useState<SessionMetrics | null>(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [windowSeconds, setWindowSeconds] = useState<number>();
  const [showRawInput, setShowRawInput] = useState(true);
  const [zoom, setZoom] = useState(0);
  const [hidden, setHidden] = useState<string[]>([]);
  const [hover, setHover] = useState<number | null>(null);
  const [scrubWindow, setScrubWindow] = useState<{ start: number; end: number } | null>(null);
  useEffect(() => {
    if (!sessionId) setScrubWindow(null);
  }, [sessionId]);
  useEffect(() => {
    if (!sessionId) return;
    const controller = new AbortController();
    setError("");
    const query = new URLSearchParams();
    if (windowSeconds !== undefined) query.set("input_window_seconds", String(windowSeconds));
    if (showRawInput) query.set("include_input_events", "true");
    void request<SessionMetrics>(`/sessions/${encodeURIComponent(sessionId)}/metrics?${query}`, { signal: controller.signal })
      .then((data) => { if (!controller.signal.aborted) setMetrics(data); })
      .catch((failure: unknown) => {
        if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : "Could not load recorded metrics.");
      });
    return () => controller.abort();
  }, [sessionId, attempt, windowSeconds, showRawInput]);
  if (!sessionId) return null;
  const errorAlert = error && <div className="alert analysis-status" role="alert"><TriangleAlert size={16} />
    <span>{error}</span><button className="text-button" onClick={() => setAttempt((value) => value + 1)}>Retry metrics</button></div>;
  if (!metrics) return { timeline: errorAlert ||
    <div className="analysis-status loading-state" role="status"><LoaderCircle className="spin" />Loading recorded metrics…</div> };
  const inputStreams = metrics.streams.filter((stream) => stream.input_window_seconds !== undefined);
  const otherStreams = metrics.streams.filter((stream) => stream.input_window_seconds === undefined);
  const savedWindow = inputStreams[0]?.input_window_seconds;
  const visibleStreams = showRawInput ? metrics.streams.map((stream) => {
    if (!stream.raw_input_channels) return stream;
    return { ...stream, channels: [...stream.channels, ...stream.raw_input_channels] };
  }) : metrics.streams;
  if (!metrics.streams.length && !metrics.markers.length) return { timeline: <EmptyState title="No recorded metrics"
    description="Record a source with numeric measurements, such as Input Activity, to see it here." /> };
  const duration = metrics.duration_seconds;
  const { start, end } = scrubWindow ?? timelineWindow(duration, position.time, zoom);
  const onScrub = (active: boolean) => {
    setScrubbing(active);
    setScrubWindow(active ? { start, end } : null);
  };
  const jumpWindow = (direction: number) => {
    setHover(null);
    const width = end - start;
    const next = direction < 0 ? Math.ceil(start / width) - 1 : Math.floor(start / width) + 1;
    position.seek(Math.max(0, Math.min(duration, next * width)));
  };
  const sourceFilter = (stream: MetricStream) => <label className="metric-filter" key={stream.uid}>
    <input type="checkbox" checked={!hidden.includes(stream.uid)} onChange={(event) => {
      const { checked } = event.currentTarget;
      setHover(null);
      setHidden((previous) => checked ? previous.filter((uid) => uid !== stream.uid) : [...previous, stream.uid]);
    }} />{stream.name}
  </label>;
  const controls = <div className="analysis-controls">
    {duration > 0 && <div className="analysis-toolbar">
      {!!otherStreams.length && <div className="metric-filters" role="group" aria-label="Other data sources">
        {otherStreams.map(sourceFilter)}
      </div>}
      <div className="timeline-zoom">
        <button className="icon-button" type="button" aria-label="Previous time window"
          disabled={!zoom || start === 0} onClick={() => jumpWindow(-1)}><ChevronLeft size={16} /></button>
        <select aria-label="Timeline zoom" value={zoom} onChange={(event) => {
          setHover(null); setZoom(Number(event.target.value));
        }}>
          <option value={0}>Full session</option>
          {[60, 30, 10, 5, 2, 1].filter((seconds) => seconds < duration).map((seconds) =>
            <option key={seconds} value={seconds}>{seconds} s window</option>)}
        </select>
        <button className="icon-button" type="button" aria-label="Next time window"
          disabled={!zoom || end === duration} onClick={() => jumpWindow(1)}><ChevronRight size={16} /></button>
      </div>
    </div>}
    {savedWindow !== undefined && <div className="input-display" role="group" aria-label="Input Activity settings">
      {duration > 0 && <div className="metric-filters">{inputStreams.map(sourceFilter)}</div>}
      <button type="button" className="button button-secondary button-small raw-events-toggle" aria-pressed={showRawInput}
        onClick={() => setShowRawInput((visible) => !visible)}>Show raw events</button>
      <form className="input-window" onSubmit={(event) => {
        event.preventDefault();
        setWindowSeconds(Number(new FormData(event.currentTarget).get("input-window")));
      }}>
        <label>Sum input events every
          <input name="input-window" type="number" defaultValue={savedWindow} min={0.1} max={3600}
            step="any" required /> seconds
        </label>
        <button type="submit" className="button button-secondary button-small">Apply</button>
      </form>
    </div>}
    {errorAlert}
  </div>;
  return {
    controls,
    timeline: duration > 0 && <Timeline key={sessionId} sessionId={sessionId} streams={visibleStreams} markers={metrics.markers} start={start} end={end}
      time={position.time} seek={position.seek} hidden={hidden} hover={hover} onHover={setHover} onScrub={onScrub}
      trackControlsHost={trackControlsHost} />,
  };
}
