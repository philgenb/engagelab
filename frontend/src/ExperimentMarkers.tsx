import { useState } from "react";
import { X } from "lucide-react";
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
  return labels.find(([value]) => value === label)?.[1] ??
    (Object.hasOwn(historicalLabels, label) ? historicalLabels[label] : label);
}

export function isPhaseMarker(label: string) {
  return labels.some(([value]) => value === label) || Object.hasOwn(historicalLabels, label);
}

export function ExperimentMarkers({ session, elapsed, busy }: {
  session: Session; elapsed: number; busy: boolean;
}) {
  const [pending, setPending] = useState(false);
  const [latest, setLatest] = useState<SessionMarker>();
  const [error, setError] = useState("");
  const [draft, setDraft] = useState("");
  const [placedLabels, setPlacedLabels] = useState<string[]>([]);
  const savedMarkers = session.markers ?? [];
  const usedLabels = new Set([...savedMarkers.map(({ label }) => label), ...placedLabels]);
  const presets = [...usedLabels].filter((label) => !isPhaseMarker(label));
  const saved = savedMarkers.at(-1);
  const last = latest && latest.seconds >= (saved?.seconds ?? 0) ? latest : saved;
  const baselineLabel = (label: string) => label === "baseline_start" || label === "baseline_end";
  const savedBaseline = savedMarkers.filter((marker) => baselineLabel(marker.label)).at(-1);
  const lastBaseline = latest && baselineLabel(latest.label) && latest.seconds >= (savedBaseline?.seconds ?? 0)
    ? latest : savedBaseline;
  const baseline = lastBaseline?.label === "baseline_start" ? Math.max(0, elapsed - lastBaseline.seconds) : null;

  async function mark(label: string, custom = false) {
    if (busy || pending) return false;
    setPending(true);
    setError("");
    try {
      const marker = await request<SessionMarker>(`/sessions/${session.id}/markers`, {
        method: "POST", body: JSON.stringify({ label, custom }),
      });
      setLatest(marker);
      setPlacedLabels((previous) => previous.includes(marker.label) ? previous : [...previous, marker.label]);
      return true;
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not save marker");
      return false;
    } finally {
      setPending(false);
    }
  }

  function cancelDraft() {
    setDraft("");
    setError("");
  }

  return <section className="panel">
    <div className="panel-heading"><h2>Session markers</h2></div>
    <div className="experiment-markers">
      {labels.map(([value, label]) => <button type="button" className="button button-secondary button-small"
        data-used={usedLabels.has(value) || undefined} title={usedLabels.has(value) ? "Used in this session" : undefined}
        key={value} disabled={busy || pending} onClick={() => void mark(value)}>{label}</button>)}
      {presets.map((label) => <button type="button" className="button button-secondary button-small custom-marker-preset"
        data-used title="Used in this session"
        key={label} disabled={busy || pending} onClick={() => void mark(label, true)}>{label}</button>)}
      <form className="custom-marker-form" onSubmit={async (event) => {
        event.preventDefault();
        const label = draft.trim();
        if (label && await mark(label, true)) setDraft("");
      }}>
        <input aria-label="Custom label" placeholder="Custom label" value={draft} maxLength={40}
          readOnly={busy || pending} onChange={(event) => setDraft(event.currentTarget.value)}
          onKeyDown={(event) => {
            if (event.key === "Escape" && !event.nativeEvent.isComposing) {
              event.preventDefault();
              cancelDraft();
            }
          }} />
        <button type="button" className="custom-marker-clear" aria-label="Cancel label entry" title="Cancel label entry"
          onClick={cancelDraft}><X size={14} aria-hidden="true" /></button>
      </form>
    </div>
    {last && <p className="marker-status" role="status">Last marker · {markerLabel(last.label)} · {formatDuration(last.seconds)}</p>}
    {baseline != null && <p className="marker-status">Baseline · {formatDuration(baseline)} / 05:00 minimum rest target</p>}
    {error && <p className="marker-status" role="alert">{error}</p>}
  </section>;
}
