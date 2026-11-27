import { Badge, StreamIcon } from "./components";
import type { LiveLane, LiveSignal, Stream } from "./types";

const statusLabels = {
  receiving: { label: "Receiving", tone: "positive" },
  waiting: { label: "Waiting for samples", tone: "neutral" },
  idle: { label: "Idle", tone: "neutral" },
  stalled: { label: "No recent samples", tone: "danger" },
} as const;
const number = new Intl.NumberFormat("en", { maximumFractionDigits: 2 });

function LaneChart({ points, signal, rate }: { points: (number | null)[]; signal: LiveSignal; rate: number }) {
  const activity = signal.kind === "video" || signal.kind === "input";
  const values = points.filter((value) => value !== null);
  const min = activity ? 0 : Math.min(...values);
  const max = activity ? Math.max(1, ...values) : Math.max(...values);
  const scale = Math.max(1, Math.abs(min), Math.abs(max));
  const maxGap = !activity && rate > 0 ? Math.ceil(1.5 * points.length / (rate * signal.window_seconds)) : 0;
  let path = "";
  let previous = -Infinity;
  points.forEach((value, index) => {
    if (value === null || (activity && value === 0)) return;
    const x = (index + 0.5) * 1000 / points.length;
    const y = max === min ? 16 : 29 - 26 * ((value / scale - min / scale) / (max / scale - min / scale));
    if (activity) path += `M${x} 29V${y}`;
    else path += index - previous <= maxGap ? `L${x} ${y}` : `M${x} ${y}h1`;
    previous = index;
  });
  return <svg className="live-lane-chart" viewBox="0 0 1000 32" preserveAspectRatio="none" aria-hidden="true">
    <path d={path} fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" vectorEffect="non-scaling-stroke" />
  </svg>;
}

function SignalLane({ lane, signal, rate }: { lane: LiveLane; signal: LiveSignal; rate: number }) {
  const latest = typeof lane.value === "number" ? number.format(lane.value) : lane.value;
  const title = signal.kind === "input" || signal.kind === "video" ? "Previous second" : "Latest sample";
  return <li className={`live-lane${lane.points ? " live-lane-with-chart" : ""}`}>
    <span>{lane.label}</span>
    {lane.points && <LaneChart points={lane.points} signal={signal} rate={rate} />}
    <span className="live-lane-value mono" title={title}>
      {latest ?? <span className="muted">No value</span>}{latest !== null && lane.unit && <small> {lane.unit}</small>}
    </span>
  </li>;
}

export function LiveStreams({ streams, offline }: { streams: Stream[]; offline: boolean }) {
  const windowSeconds = streams.find((stream) => stream.live)?.live?.window_seconds;
  return <section className="panel live-signals" aria-labelledby="live-signals-title">
    <div className="panel-heading live-signals-heading">
      <div><h2 id="live-signals-title">Live signals</h2>
        {windowSeconds !== undefined && <p>Last {windowSeconds} s</p>}</div>
      {offline && <Badge tone="warning">Monitor offline</Badge>}
    </div>
    {streams.map((stream) => {
      const signal = stream.live;
      const status = signal ? statusLabels[signal.status] : { label: "Waiting for monitor", tone: "neutral" as const };
      const age = signal?.age_seconds;
      return <section className="live-source" key={stream.uid} aria-label={stream.name}>
        <header className="live-source-header">
          <div className="stream-name"><span className="source-icon"><StreamIcon stream={stream} /></span>
            <span><h3>{stream.name}</h3><small>{stream.type} · {(stream.sample_count || 0).toLocaleString()} received</small></span>
          </div>
          <div className="live-source-status">
            {!offline && <Badge tone={status.tone}>{status.label}</Badge>}
            {age != null && !offline && <small>{age < 1 ? "Last sample just now" : `Last sample ${number.format(Math.floor(age))} s ago`}</small>}
          </div>
        </header>
        {signal && <ul className="live-lanes">{signal.lanes.map((lane, index) =>
          <SignalLane key={index} lane={lane} signal={signal} rate={stream.nominal_srate} />,
        )}</ul>}
      </section>;
    })}
  </section>;
}
