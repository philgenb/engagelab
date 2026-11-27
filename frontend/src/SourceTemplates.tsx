import type { SourceTemplates as TemplateOptions } from "./types";

function NumberField({ label, value, min, max, step = 1, onChange }: {
  label: string; value: number; min: number; max?: number; step?: number | "any"; onChange: (value: number) => void;
}) {
  return <label>{label}<input type="number" required min={min} max={max} step={step}
    value={Number.isNaN(value) ? "" : value}
    onChange={(event) => onChange(event.target.valueAsNumber)} /></label>;
}

export function SourceTemplates({ templates, change, inputWindow, setInputWindow, disabled }: {
  templates: TemplateOptions; change: (templates: TemplateOptions) => void;
  inputWindow: number; setInputWindow: (seconds: number) => void; disabled: boolean;
}) {
  const { screen, webcam, input_activity: input } = templates;
  return <section className="panel"><div className="panel-heading"><div>
    <h2>Source templates</h2><p>Enabled sources start with the recording.</p>
  </div></div>
    <fieldset className="source-templates" disabled={disabled}>
      <div className="source-template">
        <label className="template-toggle"><input type="checkbox" checked={input}
          onChange={(event) => change({ ...templates, input_activity: event.target.checked })} />Input Activity</label>
        <div className="fields">
          <NumberField label="Input sum window (seconds)" value={inputWindow} min={0.1} max={3600}
            step="any" onChange={setInputWindow} />
        </div>
        <p>Applies to the analysis. Every click is saved with its own timestamp.</p>
      </div>
      <div className="source-template">
        <label className="template-toggle"><input type="checkbox" checked={!!screen}
          onChange={(event) => change({ ...templates, screen: event.target.checked
            ? { monitor: 1, fps: 30, max_width: 1280, crf: 23 } : null })} />Screen recording</label>
        {screen && <div className="fields">
          <NumberField label="Monitor" value={screen.monitor} min={1}
            onChange={(monitor) => change({ ...templates, screen: { ...screen, monitor } })} />
          <NumberField label="Target FPS" value={screen.fps} min={1} max={60} step="any"
            onChange={(fps) => change({ ...templates, screen: { ...screen, fps } })} />
          <NumberField label="Max width (px, 0 for native)" value={screen.max_width} min={0}
            onChange={(max_width) => change({ ...templates, screen: { ...screen, max_width } })} />
          <NumberField label="H.264 quality (CRF)" value={screen.crf} min={0} max={51}
            onChange={(crf) => change({ ...templates, screen: { ...screen, crf } })} />
        </div>}
      </div>
      <div className="source-template">
        <label className="template-toggle"><input type="checkbox" checked={!!webcam}
          onChange={(event) => change({ ...templates, webcam: event.target.checked
            ? { device: 0, fps: 30, width: 1280, height: 720, crf: 23 } : null })} />Webcam</label>
        {webcam && <div className="fields">
          <NumberField label="Camera" value={webcam.device} min={0}
            onChange={(device) => change({ ...templates, webcam: { ...webcam, device } })} />
          <NumberField label="Target FPS" value={webcam.fps} min={1} max={60} step="any"
            onChange={(fps) => change({ ...templates, webcam: { ...webcam, fps } })} />
          <NumberField label="Width (px)" value={webcam.width} min={2} step={2}
            onChange={(width) => change({ ...templates, webcam: { ...webcam, width } })} />
          <NumberField label="Height (px)" value={webcam.height} min={2} step={2}
            onChange={(height) => change({ ...templates, webcam: { ...webcam, height } })} />
          <NumberField label="H.264 quality (CRF)" value={webcam.crf} min={0} max={51}
            onChange={(crf) => change({ ...templates, webcam: { ...webcam, crf } })} />
        </div>}
      </div>
    </fieldset>
  </section>;
}
