import { useEffect, useMemo, useRef, useState } from "react";
import { ArrowDownToLine, LoaderCircle, Maximize, Pause, Play, RefreshCw, TriangleAlert, Video } from "lucide-react";
import { useAnalysisTimeline } from "./AnalysisTimeline";
import { request } from "./api";
import { Badge, EmptyState, formatDuration } from "./components";
import { RawInputEvents } from "./RawInputEvents";
import type { Session, Stream } from "./types";
import { SynchronizedPlayback, videoTarget } from "./videoPlayback";
import type { VideoTiming } from "./videoPlayback";
import { VideoLayout } from "./VideoLayout";
import { formatTimelineTime } from "./metricTimeline";

type VideoSource = { stream: Stream; index: number; base: string };
type PlaybackView = "analysis" | "raw-events";

function LivePreview({ url, source }: { url: string; source: string }) {
  const [attempt, setAttempt] = useState(0);
  const [failed, setFailed] = useState(false);
  const [loaded, setLoaded] = useState(false);
  return <div className="video-preview">
    {!failed && <img key={attempt} src={`${url}?attempt=${attempt}`} alt={`${source} live preview`}
      onLoad={() => setLoaded(true)} onError={() => { setFailed(true); setLoaded(false); }} />}
    {(!loaded || failed) && <div className="preview-placeholder" role="status">
      {failed ? <TriangleAlert size={24} /> : <Video size={24} />}
      <strong>{failed ? "Live preview unavailable" : "Waiting for the first frame…"}</strong>
      <span>{failed ? `Check the ${source} publisher and its capture permission.` : "The preview appears when video frames arrive."}</span>
      {failed && <button className="button button-secondary" onClick={() => {
        setFailed(false); setLoaded(false); setAttempt((value) => value + 1);
      }}><RefreshCw size={15} />Retry preview</button>}
    </div>}
  </div>;
}

function RecordedStage({ session, sources, view }: {
  session: Session; sources: VideoSource[]; view?: PlaybackView;
}) {
  const [timings, setTimings] = useState<Record<number, VideoTiming> | null>(null);
  const [error, setError] = useState("");
  const [playing, setPlaying] = useState(false);
  const [time, setTime] = useState(0);
  const [rate, setRate] = useState(1);
  const [buffering, setBuffering] = useState(false);
  const [showBuffering, setShowBuffering] = useState(false);
  const [loadedFrames, setLoadedFrames] = useState<Record<number, number>>({});
  const [retry, setRetry] = useState(0);
  const [trackControlsHost, setTrackControlsHost] = useState<HTMLDivElement | null>(null);
  const cursor = useRef(0);
  const scrubbing = useRef(false);
  const media = useRef(new Map<number, HTMLVideoElement>());
  const duration = session.duration_seconds || 0;
  const available = useMemo(() => sources.filter(({ stream }) => stream.video_status === "ready"), [sources]);
  useEffect(() => {
    const controller = new AbortController();
    setTimings(null); setError(""); setPlaying(false); setBuffering(false);
    void Promise.all(available.map(async (source) => [source.index,
      await request<VideoTiming>(`/sessions/${encodeURIComponent(session.id)}/streams/${source.index}/video-timing`, { signal: controller.signal }),
    ] as const)).then((items) => {
      if (!controller.signal.aborted) setTimings(Object.fromEntries(items));
    }).catch((error: unknown) => {
      if (!controller.signal.aborted) setError(`Could not load LSL synchronization: ${error instanceof Error ? error.message : "Unknown error"}`);
    });
    return () => controller.abort();
  }, [session.id, available, retry]);
  const engine = useMemo(() => timings ? new SynchronizedPlayback(available.map((source) => ({
    media: () => media.current.get(source.index), points: timings[source.index].points,
  })), duration, (message) => { setError(message); setPlaying(false); }) : null,
  [timings, available, duration]);
  useEffect(() => () => engine?.pause(), [engine]);
  useEffect(() => { engine?.seek(cursor.current); }, [engine]);
  useEffect(() => {
    if (!engine) return;
    engine.rate = rate;
  }, [engine, rate]);
  useEffect(() => { scrubbing.current = false; }, [view, session.id]);
  useEffect(() => {
    if (!engine || !playing) { engine?.pause(); return; }
    engine.play();
    let frame = 0;
    let previous = performance.now();
    let painted = 0;
    const animate = (now: number) => {
      const elapsed = now - previous;
      previous = now;
      if (scrubbing.current) {
        frame = requestAnimationFrame(animate);
        return;
      }
      engine.tick(elapsed / 1000);
      if (now - painted > 80 || !engine.playing) {
        cursor.current = engine.time;
        setTime(engine.time); setBuffering(engine.buffering); painted = now;
      }
      if (engine.playing) frame = requestAnimationFrame(animate); else setPlaying(false);
    };
    frame = requestAnimationFrame(animate);
    const hide = () => { if (document.hidden) { engine.pause(); setPlaying(false); } };
    document.addEventListener("visibilitychange", hide);
    return () => { cancelAnimationFrame(frame); engine.pause(); document.removeEventListener("visibilitychange", hide); };
  }, [playing, engine]);
  const ready = duration > 0 && !!engine && available.every(({ index }) => loadedFrames[index] === retry);
  useEffect(() => {
    if (!playing || !buffering) {
      setShowBuffering(false);
      return;
    }
    const timeout = window.setTimeout(() => setShowBuffering(true), 350);
    return () => window.clearTimeout(timeout);
  }, [playing, buffering]);
  useEffect(() => {
    if ((!ready && !playing) || error) return;
    const handleSpace = (event: KeyboardEvent) => {
      if (event.code !== "Space" || event.defaultPrevented || event.isComposing ||
        event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
      if (event.target instanceof Element && event.target.closest(
        "button, input, select, textarea, a[href], [role=slider], [contenteditable]:not([contenteditable='false'])",
      )) return;
      event.preventDefault();
      if (!event.repeat) setPlaying((value) => !value);
    };
    document.addEventListener("keydown", handleSpace);
    return () => document.removeEventListener("keydown", handleSpace);
  }, [ready, playing, error]);
  function seek(value: number) {
    const next = Math.max(0, Math.min(value, duration));
    cursor.current = next;
    engine?.seek(next);
    setTime(next);
  }
  const position = { duration, time, seek };
  const analysis = useAnalysisTimeline(view === "analysis" ? session.id : undefined, position, trackControlsHost, (active) => {
    scrubbing.current = active;
    if (active) setBuffering(false);
  });
  function video(source: VideoSource) {
    if (source.stream.video_status !== "ready") return <div className="source-unavailable">
      <TriangleAlert size={20} /><span>{source.stream.video_error || "No video available"}</span></div>;
    const element = media.current.get(source.index);
    const outside = timings && element && Number.isFinite(element.duration) &&
      !videoTarget(timings[source.index].points, time, element.duration);
    const frameLoaded = () => setLoadedFrames((loaded) => loaded[source.index] === retry
      ? loaded : { ...loaded, [source.index]: retry });
    return <>
      <video key={retry} className="stage-video" muted playsInline preload="auto"
        aria-label={`${source.stream.name} recording`} src={`${source.base}/video`}
        ref={(element) => { if (element) media.current.set(source.index, element); else media.current.delete(source.index); }}
        onLoadedMetadata={() => engine?.seek(engine.time)}
        onLoadedData={frameLoaded} onCanPlay={frameLoaded}
        onError={() => { setError(`Could not load ${source.stream.name}.`); setPlaying(false); }} />
      {outside && <div className="source-unavailable"><Video size={20} /><span>No recording at this session time</span></div>}
    </>;
  }
  const hasVideo = available.length > 0;
  const status = error ? null : !ready ? "Loading recording…"
    : playing && buffering && showBuffering ? "Buffering recording…" : null;
  const displayTime = view ? (seconds: number) => formatTimelineTime(seconds, 2) : formatDuration;
  return <div className={`recorded-stage${view ? " analysis-workspace" : ""}${view && hasVideo ? " analysis-with-video" : ""}${view === "analysis" ? " analysis-review" : ""}`}>
    {analysis?.controls}
    <div className="session-player">
      {hasVideo && <VideoLayout sources={sources} render={video} toolsAbove={view === "analysis"}>
        {status && <div className="video-playback-status" role="status"><LoaderCircle size={14} className="spin" />{status}</div>}
      </VideoLayout>}
      <div className="playback-controls">
        {view === "analysis" && <div className="track-controls-host" ref={setTrackControlsHost} />}
        <button className="icon-button playback-toggle" aria-label={playing ? "Pause session" : "Play session"} aria-keyshortcuts="Space"
          disabled={!ready || !!error} onClick={() => setPlaying((value) => !value)}>
          {playing ? <Pause size={20} /> : <Play size={20} />}</button>
        <span className="mono playback-time">{displayTime(time)} / {displayTime(duration)}</span>
        <input className="session-seek" type="range" aria-label="Session playback position" min={0}
          max={duration} step={0.01} value={time}
          disabled={view ? !duration : !ready || !!error}
          aria-valuetext={`${time.toFixed(2)} seconds into the session`}
          onChange={(event) => seek(Number(event.target.value))} />
        <select aria-label="Session playback speed" value={rate} onChange={(event) => setRate(Number(event.target.value))}>
          {[0.5, 1, 1.5, 2].map((value) => <option value={value} key={value}>{value}×</option>)}
        </select>
      </div>
      {error && <div className="alert" role="alert"><TriangleAlert size={16} /><span>{error}</span>
        <button className="text-button" onClick={() => setRetry((value) => value + 1)}>Retry synchronization</button></div>}
    </div>
    {analysis?.timeline}
    {view === "raw-events" && <RawInputEvents sessionId={session.id} position={position} />}
  </div>;
}

export function SessionVideos({ session, view }: { session: Session; view?: PlaybackView }) {
  const active = session.status === "recording";
  const sources = useMemo(() => session.streams.map((stream, index) => ({
    stream, index, base: `/api/sessions/${encodeURIComponent(session.id)}/streams/${index}`,
  })).filter(({ stream }) => stream.video_format === "mp4")
    .sort((a, b) => Number(/webcam/i.test(a.stream.type)) - Number(/webcam/i.test(b.stream.type))),
  [session.id, session.streams]);
  const panel = useRef<HTMLElement>(null);
  if (!sources.length && !view) return null;
  const webcam = sources.length > 0 && /webcam/i.test(sources[0].stream.type);
  const title = sources.length === 0 ? "Session playback" : active
    ? webcam ? "Live webcam" : "Live gameplay"
    : webcam ? "Webcam recording" : "Gameplay recording";
  return <section className="panel video-panel" data-view={active ? undefined : view} ref={panel}>
    <div className="panel-heading"><div><h2>{title}</h2>
      {!!sources.length && <p>{sources.map(({ stream }) => stream.name).join(" + ")}</p>}</div>
      {!!sources.length && <div className="video-toolbar">{active ? <Badge tone="warning">Live · up to 5 fps preview</Badge> : <Badge tone="positive">LSL session timeline</Badge>}
        <button className="icon-button" aria-label="Fullscreen gameplay and webcam" onClick={() => {
          if (document.fullscreenElement) void document.exitFullscreen(); else void panel.current?.requestFullscreen().catch(() => undefined);
        }}><Maximize size={16} /></button>
      </div>}
    </div>
    {active ? <VideoLayout sources={sources} render={(source) => <LivePreview url={`${source.base}/preview`} source={source.stream.name} />} />
      : view || sources.some(({ stream }) => stream.video_status === "ready")
        ? <RecordedStage key={session.id} session={session} sources={sources} view={view} />
        : <EmptyState title="No video frames saved" description={sources.find(({ stream }) => stream.video_error)?.stream.video_error || "No finalized video is available."} />}
    {sources.filter(({ stream }) => stream.video_warning).map(({ stream }) => <div className="alert" role="alert" key={stream.uid}><TriangleAlert size={16} />{stream.video_warning}</div>)}
    {active ? <div className="panel-footnote"><Video size={14} />The MP4 records at the configured capture rate. Preview quality is reduced to limit load.</div>
      : sources.some(({ stream }) => stream.video_status === "ready") && <div className="video-downloads">{sources.filter(({ stream }) => stream.video_status === "ready").map((source) =>
        <a className="button button-secondary" key={source.stream.uid} href={`${source.base}/video?download=true`} download><ArrowDownToLine size={15} />{source.stream.name} MP4</a>)}</div>}
  </section>;
}
