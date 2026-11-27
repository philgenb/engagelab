import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Keyboard, Monitor, SlidersHorizontal, Video, X } from "lucide-react";
import type { ScreenTemplate, SourceTemplates as TemplateOptions, WebcamTemplate } from "./types";

type TemplateName = keyof TemplateOptions;

const sources = {
  input_activity: { title: "Input Activity", icon: Keyboard },
  screen: { title: "Screen recording", icon: Monitor },
  webcam: { title: "Webcam", icon: Video },
};

function NumberField({ label, value, min, max, step = 1, onChange }: {
  label: string; value: number; min: number; max?: number; step?: number | "any"; onChange: (value: number) => void;
}) {
  return <label>{label}<input type="number" required min={min} max={max} step={step}
    value={Number.isNaN(value) ? "" : value}
    onChange={(event) => onChange(event.target.valueAsNumber)} /></label>;
}

function TemplateDialog({ source, templates, disabled, onSave, onClose }: {
  source: TemplateName; templates: TemplateOptions; disabled: boolean;
  onSave: (templates: TemplateOptions) => void; onClose: () => void;
}) {
  const [draft, setDraft] = useState(templates);
  const dialog = useRef<HTMLDialogElement>(null);
  const { title, icon: Icon } = sources[source];
  const { screen, webcam } = draft;

  useEffect(() => {
    const current = dialog.current;
    if (current && !current.open) current.showModal();
  }, []);

  function updateScreen(settings: Partial<ScreenTemplate>) {
    setDraft((current) => ({ ...current, screen: { ...current.screen, settings: { ...current.screen.settings, ...settings } } }));
  }

  function updateWebcam(settings: Partial<WebcamTemplate>) {
    setDraft((current) => ({ ...current, webcam: { ...current.webcam, settings: { ...current.webcam.settings, ...settings } } }));
  }

  return createPortal(<dialog className="confirmation-dialog template-dialog" ref={dialog}
    onClose={onClose} aria-labelledby="template-dialog-title">
    <button type="button" className="icon-button dialog-close" aria-label="Close settings"
      onClick={() => dialog.current?.close()}><X size={18} /></button>
    <div className="template-dialog-heading">
      <span className="source-icon"><Icon aria-hidden="true" /></span>
      <h2 id="template-dialog-title">{title} settings</h2>
    </div>
    <form onSubmit={(event) => {
      event.preventDefault();
      event.stopPropagation();
      if (disabled) return;
      onSave({ ...templates, [source]: draft[source] });
      dialog.current?.close();
    }}>
      <fieldset className="fields template-fields" disabled={disabled}>
        {source === "input_activity" && <div className="template-field-wide">
          <NumberField label="Input sum window (seconds)" value={draft.input_activity.windowSeconds}
            min={0.1} max={3600} step="any"
            onChange={(windowSeconds) => setDraft({ ...draft, input_activity: { ...draft.input_activity, windowSeconds } })} />
          <p>Sets the window length for analysis. Each click keeps its own timestamp.</p>
        </div>}
        {source === "screen" && <>
          <NumberField label="Monitor" value={screen.settings.monitor} min={1}
            onChange={(monitor) => updateScreen({ monitor })} />
          <NumberField label="Target FPS" value={screen.settings.fps} min={1} max={60} step="any"
            onChange={(fps) => updateScreen({ fps })} />
          <NumberField label="Max width (px, 0 for native)" value={screen.settings.max_width}
            min={screen.settings.max_width === 0 ? 0 : 2}
            onChange={(max_width) => updateScreen({ max_width })} />
          <NumberField label="H.264 quality (CRF)" value={screen.settings.crf} min={0} max={51}
            onChange={(crf) => updateScreen({ crf })} />
        </>}
        {source === "webcam" && <>
          <NumberField label="Camera" value={webcam.settings.device} min={0}
            onChange={(device) => updateWebcam({ device })} />
          <NumberField label="Target FPS" value={webcam.settings.fps} min={1} max={60} step="any"
            onChange={(fps) => updateWebcam({ fps })} />
          <NumberField label="Width (px)" value={webcam.settings.width} min={2} step={2}
            onChange={(width) => updateWebcam({ width })} />
          <NumberField label="Height (px)" value={webcam.settings.height} min={2} step={2}
            onChange={(height) => updateWebcam({ height })} />
          <NumberField label="H.264 quality (CRF)" value={webcam.settings.crf} min={0} max={51}
            onChange={(crf) => updateWebcam({ crf })} />
        </>}
      </fieldset>
      <div className="dialog-actions">
        <button type="button" className="button button-secondary" onClick={() => dialog.current?.close()}>Cancel</button>
        <button type="submit" className="button button-primary" disabled={disabled}>Save settings</button>
      </div>
    </form>
  </dialog>, document.body);
}

export function SourceTemplates({ templates, change, disabled }: {
  templates: TemplateOptions; change: (templates: TemplateOptions) => void; disabled: boolean;
}) {
  const [configuring, setConfiguring] = useState<TemplateName | null>(null);
  const summaries = {
    input_activity: `${templates.input_activity.windowSeconds} s analysis window`,
    screen: `Monitor ${templates.screen.settings.monitor} · ${templates.screen.settings.fps} fps`,
    webcam: `Camera ${templates.webcam.settings.device} · ${templates.webcam.settings.fps} fps`,
  };

  return <section className="panel">
    <div className="panel-heading"><div>
      <h2>Source templates</h2><p>Included sources start with the recording.</p>
    </div></div>
    <fieldset className="source-templates" disabled={disabled} aria-label="Source templates">
      {(Object.keys(sources) as TemplateName[]).map((source) => {
        const { title, icon: Icon } = sources[source];
        const settings = templates[source];
        return <div key={source} className={`source-template${settings.enabled ? " is-selected" : ""}`}>
          <div className="template-card-top">
            <span className="source-icon"><Icon aria-hidden="true" /></span>
            <label className="template-toggle">
              <input type="checkbox" role="switch" checked={settings.enabled} aria-label={`Include ${title}`}
                onChange={(event) => change({ ...templates, [source]: { ...settings, enabled: event.target.checked } })} />
              <span>Include</span>
              <span className="template-toggle-track" aria-hidden="true" />
            </label>
          </div>
          <div>
            <h3>{title}</h3>
            <p>{summaries[source]}</p>
          </div>
          <button type="button" className="button button-secondary button-small template-configure"
            aria-label={`Configure ${title}`} aria-haspopup="dialog" onClick={() => setConfiguring(source)}>
            <SlidersHorizontal size={14} aria-hidden="true" />Configure
          </button>
        </div>;
      })}
    </fieldset>
    {configuring && <TemplateDialog key={configuring} source={configuring} templates={templates} disabled={disabled}
      onSave={change} onClose={() => setConfiguring(null)} />}
  </section>;
}
