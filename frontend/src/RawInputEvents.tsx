import { useEffect, useState } from "react";
import { ChevronLeft, ChevronRight, Crosshair, LoaderCircle } from "lucide-react";
import { request } from "./api";
import { EmptyState } from "./components";
import { formatTimelineTime } from "./metricTimeline";
import type { TimelinePosition } from "./metricTimeline";
import type { Stream } from "./types";

type InputEvent = {
  seconds: number;
  values: [
    keyPresses: number, clicks: number, distance: number, button: number, state: number,
    keyReleases?: number, keysHeld?: number, holdSeconds?: number,
  ];
};
type EventPage = { offset: number; total: number; events: InputEvent[] };
type InputStream = Pick<Stream, "uid" | "name">;

const pageSize = 25;
const buttonNames: Record<number, string> = { 1: "Left", 2: "Right", 3: "Middle", 4: "X1", 5: "X2" };
const eventValueFormat = new Intl.NumberFormat("en", { maximumFractionDigits: 3 });

function eventLabel(event: InputEvent) {
  const [keys, clicks, distance, , state, keyReleases, , holdSeconds] = event.values;
  if (clicks) return "Mouse press";
  if (state < 0) return "Mouse release";
  if (keys) return "Key press";
  if (keyReleases) return holdSeconds == null ? "Key release"
    : `Key release · ${eventValueFormat.format(holdSeconds)} s held`;
  if (distance) return "Pointer movement";
  return "Input event";
}

export function RawInputEvents({ sessionId, position }: {
  sessionId: string; position: TimelinePosition;
}) {
  const [streams, setStreams] = useState<InputStream[] | null>(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setError("");
    void request<InputStream[]>(`/sessions/${encodeURIComponent(sessionId)}/input-events/streams`,
      { signal: controller.signal })
      .then((data) => { if (!controller.signal.aborted) setStreams(data); })
      .catch((failure: unknown) => {
        if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : "Could not load input sources.");
      });
    return () => controller.abort();
  }, [sessionId, attempt]);

  if (error) return <div className="alert analysis-status" role="alert">
    <span>{error}</span><button className="text-button" type="button" onClick={() => setAttempt((value) => value + 1)}>Retry</button>
  </div>;
  if (!streams) return <div className="loading-state" role="status"><LoaderCircle className="spin" />Loading input sources…</div>;
  if (!streams.length) return <EmptyState title="No raw input events" description="This session has no raw Input Activity stream." />;
  return <InputEventTable sessionId={sessionId} streams={streams} position={position} />;
}

function InputEventTable({ sessionId, streams, position }: {
  sessionId: string; streams: InputStream[]; position: TimelinePosition;
}) {
  const [query, setQuery] = useState({ uid: streams[0].uid, kind: "all", offset: 0, at: null as number | null });
  const [page, setPage] = useState<EventPage | null>(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    const params = new URLSearchParams({
      stream_uid: query.uid, kind: query.kind, offset: String(query.offset), limit: String(pageSize),
    });
    if (query.at !== null) params.set("at_seconds", String(query.at));
    setError("");
    setPage(null);
    void request<EventPage>(`/sessions/${encodeURIComponent(sessionId)}/input-events?${params}`,
      { signal: controller.signal })
      .then((data) => { if (!controller.signal.aborted) setPage(data); })
      .catch((failure: unknown) => {
        if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : "Could not load input events.");
      });
    return () => controller.abort();
  }, [sessionId, query, attempt]);

  const paginate = (offset: number) => setQuery({ ...query, offset, at: null });
  return <section className="raw-input analysis-options" aria-label="Raw input events">
    <h2>Raw input events</h2>
    <div className="raw-input-toolbar">
      {streams.length > 1 && <select aria-label="Input stream" value={query.uid}
        onChange={(event) => setQuery({ ...query, uid: event.target.value, offset: 0, at: null })}>
        {streams.map((stream, index) => <option key={stream.uid} value={stream.uid}>
          {stream.name} {index + 1}
        </option>)}
      </select>}
      <select aria-label="Event type" value={query.kind} onChange={(event) =>
        setQuery({ ...query, kind: event.target.value, offset: 0, at: null })}>
        <option value="all">All events</option>
        <option value="clicks">Clicks</option>
        <option value="mouse_buttons">Mouse presses and releases</option>
        <option value="key_presses">Key presses</option>
        <option value="key_releases">Key releases</option>
        <option value="mouse_moves">Pointer movement</option>
      </select>
      <button type="button" className="button button-secondary button-small"
        onClick={() => setQuery({ ...query, offset: 0, at: position.time })}>
        <Crosshair size={14} aria-hidden="true" />Locate playhead
      </button>
    </div>
    {error ? <div className="alert analysis-status" role="alert">
      <span>{error}</span><button className="text-button" type="button" onClick={() => setAttempt((value) => value + 1)}>Retry</button>
    </div> : !page ? <div className="loading-state" role="status"><LoaderCircle className="spin" />Loading input events…</div>
      : !page.total ? <p role="status">No matching input events.</p>
      : <>
        <div className="table-scroll">
          <table className="raw-input-table">
            <thead><tr><th scope="col">Session time</th><th scope="col">Event</th>
              <th scope="col">Button</th><th scope="col">Distance</th></tr></thead>
            <tbody>{page.events.map((event, index) => <tr key={page.offset + index}>
              <td><button type="button" className="text-button mono" onClick={() => position.seek(event.seconds)}
                title={`${event.seconds.toFixed(6)} s into session`}>
                {formatTimelineTime(event.seconds, 3)}
              </button></td>
              <td>{eventLabel(event)}</td>
              <td>{event.values[3] ? (buttonNames[event.values[3]] ?? "Other") : "–"}</td>
              <td>{event.values[2] ? `${eventValueFormat.format(event.values[2])} px` : "–"}</td>
            </tr>)}</tbody>
          </table>
        </div>
        <div className="raw-input-pagination">
          <span role="status">{page.offset + 1}–{page.offset + page.events.length} of {page.total.toLocaleString()} events</span>
          <button type="button" className="icon-button" aria-label="Previous events"
            disabled={page.offset === 0} onClick={() => paginate(Math.max(0, page.offset - pageSize))}><ChevronLeft size={16} /></button>
          <button type="button" className="icon-button" aria-label="Next events"
            disabled={page.offset + page.events.length >= page.total} onClick={() => paginate(page.offset + pageSize)}><ChevronRight size={16} /></button>
        </div>
      </>}
  </section>;
}
