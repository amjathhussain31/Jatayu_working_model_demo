import { useRef, useState } from "react";
import { FileUp, Play, ShieldAlert, Sparkles } from "lucide-react";

interface UploadViewProps {
  loading: boolean;
  injectFault: boolean;
  onToggleInjectFault: (val: boolean) => void;
  onUploadFile: (file: File) => void;
  onUseSampleCircular: () => void;
  onRunInjectionScenario: () => void;
  circularId?: string | null;
  clauseCount?: number;
}

export function UploadView({
  loading,
  injectFault,
  onToggleInjectFault,
  onUploadFile,
  onUseSampleCircular,
  onRunInjectionScenario,
  circularId,
  clauseCount,
}: UploadViewProps) {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [dragOver, setDragOver] = useState(false);

  const handleFiles = (files: FileList | null) => {
    if (!files || files.length === 0) return;
    onUploadFile(files[0]);
  };

  return (
    <div className="card">
      <div className="card-title">
        <span>Circular Intake &amp; PDF Ingestion</span>
        {circularId && (
          <span className="chip chip-code">
            Loaded: {circularId} ({clauseCount ?? 0} clauses)
          </span>
        )}
      </div>

      <p className="muted" style={{ marginTop: 0 }}>
        Upload an RBI regulatory circular PDF or launch the workflow directly with the real RBI e-mandate
        circular (<code>RBI/2023-2024/88</code>, Dec 12 2023). Circular text is treated strictly as
        untrusted data.
      </p>

      <div
        className={`drop-zone ${dragOver ? "drag-over" : ""}`}
        onDragOver={(e) => {
          e.preventDefault();
          setDragOver(true);
        }}
        onDragLeave={() => setDragOver(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragOver(false);
          handleFiles(e.dataTransfer.files);
        }}
        onClick={() => inputRef.current?.click()}
      >
        <input
          ref={inputRef}
          type="file"
          accept=".pdf,application/pdf"
          style={{ display: "none" }}
          onChange={(e) => handleFiles(e.target.files)}
        />
        <FileUp size={34} color="#0F4C5C" />
        <div style={{ fontWeight: 700, fontSize: 16, marginTop: 8 }}>
          Drop an RBI Circular PDF here, or click to browse
        </div>
        <div className="muted" style={{ marginTop: 4 }}>
          PyMuPDF extracts numbered paragraph clauses and bounding boxes for provenance highlighting.
        </div>
      </div>

      <div
        style={{
          marginTop: 18,
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: 16,
          flexWrap: "wrap",
        }}
      >
        <label style={{ display: "inline-flex", alignItems: "center", gap: 8, cursor: "pointer" }}>
          <input
            type="checkbox"
            checked={injectFault}
            onChange={(e) => onToggleInjectFault(e.target.checked)}
            disabled={loading}
          />
          <span>
            <strong>Demo Fault Injection (INJECT_FAULT)</strong> — intentionally make 1st draft fail boundary
            validation so Attempt 1 → Attempt 2 retry loop is visible
          </span>
        </label>

        <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
          <button
            type="button"
            className="btn btn-danger-outline"
            onClick={onRunInjectionScenario}
            disabled={loading}
          >
            <ShieldAlert size={16} /> Run Prompt-Injection Scenario
          </button>
          <button
            type="button"
            className="btn btn-ai"
            onClick={onUseSampleCircular}
            disabled={loading}
          >
            {loading ? <Sparkles size={16} /> : <Play size={16} />}
            {loading ? "Running Workflow..." : "Use sample RBI circular"}
          </button>
        </div>
      </div>
    </div>
  );
}
