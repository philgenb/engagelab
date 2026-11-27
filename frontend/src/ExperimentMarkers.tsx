import { useState } from "react";
import { request } from "./api";
import { formatDuration } from "./components";
import type { Session, SessionMarker } from "./types";

const labels = [
  ["baseline_start", "Start baseline"], ["baseline_end", "End baseline"],
  ["game_start", "Start game"], ["game_end", "End game"],
];

const historicalLabels: Record<string, string> = {
  questionnaire_start: "Start questionnaire",
  questionnaire_end: "End questionnaire",
};

export function markerLabel(label: string) {
  return labels.find(([value]) => value === label)?.[1] ?? historicalLabels[label] ?? label;
}

export function ExperimentMarkers({ session, elapsed, busy }: {
  session: Session; elapsed: number; busy: boolean;
}) {
  const [pending, setPending] = useState(false);
  const [latest, setLatest] = useState<SessionMarker>();
  const [error, setError] = useState("");
  const savedMarkers = session.markers ?? [];
  const saved = savedMarkers.at(-1);
  const last = latest && latest.seconds >= (saved?.seconds ?? 0) ? latest : saved;
  const baselineLabel = (label: string) => label === "baseline_start" || label === "baseline_end";
  const savedBaseline = savedMarkers.filter((marker) => baselineLabel(marker.label)).at(-1);
  const lastBaseline = latest && baselineLabel(latest.label) && latest.seconds >= (savedBaseline?.seconds ?? 0)
    ? latest : savedBaseline;
  const baseline = lastBaseline?.label === "baseline_start" ? Math.max(0, elapsed - lastBaseline.seconds) : null;

  async function mark(label: string) {
    setPending(true);
    setError("");
    try {
      setLatest(await request<SessionMarker>(`/sessions/${session.id}/markers`, {
        method: "POST", body: JSON.stringify({ label }),
      }));
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not save marker");
    } finally {
      setPending(false);
    }
  }

  return <section className="panel">
    <div className="panel-heading"><h2>Session markers</h2></div>
    <div className="experiment-markers">
      {labels.map(([value, label]) => <button type="button" className="button button-secondary button-small"
        key={value} disabled={busy || pending} onClick={() => void mark(value)}>{label}</button>)}
    </div>
    {last && <p className="marker-status" role="status">Last marker · {markerLabel(last.label)} · {formatDuration(last.seconds)}</p>}
    {baseline != null && <p className="marker-status">Baseline · {formatDuration(baseline)} / 05:00 minimum rest target</p>}
    {error && <p className="marker-status" role="alert">{error}</p>}
  </section>;
}
