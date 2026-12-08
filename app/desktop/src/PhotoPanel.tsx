import { useCallback, useRef, useState } from "react";
import { Camera, RefreshCw, Send, Trash2 } from "lucide-react";
import { api, imageUrl } from "./api";
import type { PhotoPhase, SessionImage } from "./types";
import { Badge, Button, Card, Modal, Notes, fmtClock, useToast } from "./ui";

const TONE: Record<PhotoPhase, "ok" | "warn" | "err" | "info" | ""> = {
  staged: "info", queued: "", reading: "info", waiting_for_quota: "warn", waiting_for_provider: "warn", retrying: "warn", done: "ok", failed: "err",
};

/** What the Vision Agent read from a photo: description, formulas (rendered), and every part it was unsure about. */
export function PhotoResult({ im }: { im: SessionImage }) {
  if (im.phase !== "done") return <div className="small muted">{im.phase_label}{im.error ? `: ${im.error}` : "."}</div>;
  return (
    <div className="selectable" style={{ display: "grid", gap: 8 }}>
      <div className="small" style={{ whiteSpace: "pre-wrap" }}>{im.description || "Nothing readable was found in this photo."}</div>
      {im.latex.length > 0 && <div><div className="xs faint">Formulas read from the photo</div><Notes source={im.latex.map((l) => `$$${l}$$`).join("\n\n")} /></div>}
      {im.uncertain.length > 0 && (
        <div><div className="xs" style={{ color: "var(--warn)" }}>Unclear or unreadable parts</div>
          <ul className="small" style={{ margin: "2px 0 0", paddingLeft: 18 }}>{im.uncertain.map((u, i) => <li key={i}>{u}</li>)}</ul></div>
      )}
      {im.is_mock === 1 && <Badge tone="mock" title="Produced by a test model, not a real provider">Test data</Badge>}
    </div>
  );
}

/**
 * Photos of a lesson. A photo added during recording stays "Ready to analyze" for a few seconds: it can be previewed,
 * replaced or removed. After that (or at once with "Analyze now", or when the lesson stops) it is sent for analysis.
 */
export function PhotoPanel({ images, recording, over, onChange, onAddPhoto }: {
  images: SessionImage[] | null; recording: boolean; over: boolean; onChange: () => void; onAddPhoto: () => void;
}) {
  const toast = useToast();
  const [open, setOpen] = useState<number | null>(null);
  const [busy, setBusy] = useState<number | null>(null);
  const seen = useRef({ at: performance.now(), data: images });
  if (seen.current.data !== images) seen.current = { at: performance.now(), data: images };
  const left = (im: SessionImage) => im.release_in_s === null ? null : Math.max(0, Math.ceil(im.release_in_s - (performance.now() - seen.current.at) / 1000));

  const act = useCallback(async (id: number, fn: () => Promise<unknown>, ok: string) => {
    setBusy(id);
    try { await fn(); toast("ok", ok); }
    catch (e) { toast("err", e instanceof Error ? e.message : "The photo could not be updated"); }
    finally { setBusy(null); onChange(); }
  }, [toast, onChange]);

  const replace = async (im: SessionImage) => {
    if (!window.ua) return;
    const [p] = await window.ua.pickFiles("images");
    if (p) act(im.id, () => api.replaceImage(im.id, p), "Photo replaced");
  };

  const picked = images?.find((i) => i.id === open) ?? null;
  return (
    <Card title="Photos" icon={<Camera size={15} />} right={recording && <Button size="sm" onClick={onAddPhoto}>Add photo</Button>}>
      <div className={`dropzone ${over ? "over" : ""}`} style={{ padding: 12 }}>
        <div className="xs">{recording ? <>Drop photos, paste with <span className="kbd">Ctrl</span> <span className="kbd">V</span>, or press <span className="kbd">Ctrl</span> <span className="kbd">Shift</span> <span className="kbd">P</span>. You can add several; each one waits a few seconds so you can replace or remove it.</> : "Photos can be added while recording."}</div>
      </div>
      {images && images.length > 0 && (
        <div className="photo-list" style={{ marginTop: 10 }}>
          {[...images].sort((a, b) => Number(b.phase === "staged") - Number(a.phase === "staged") || b.id - a.id).map((im) => {   // actionable (staged) first, then newest first
            const secs = left(im);
            return (
              <div className="photo-row" key={im.id}>
                <button className="photo-thumb" onClick={() => setOpen(im.id)} aria-label={`Open photo taken at ${fmtClock(im.at_s)}`}>
                  <img src={imageUrl(im.id, im.added_at)} alt={`Photo at ${fmtClock(im.at_s)}`} />
                </button>
                <div className="photo-main">
                  <div className="photo-head">
                    <span className="small tnum" title="Time in the lesson">{fmtClock(im.at_s).slice(3)}</span>
                    <Badge tone={TONE[im.phase]} title={im.error || undefined}>{im.phase === "staged" && secs !== null ? `${im.phase_label} · ${secs} s` : im.phase_label}</Badge>
                    {im.notes.length > 0
                      ? <Badge tone="ok" title={`Cited in: ${im.notes.map((n) => n.heading).join(", ")}`}>In notes · {im.notes[0].heading.slice(0, 22)}{im.notes[0].heading.length > 22 ? "…" : ""}{im.notes.length > 1 ? ` +${im.notes.length - 1}` : ""}</Badge>
                      : im.used_in_notes === 1 && <Badge tone="ok" title="The Writing Agent has used this photo">In notes</Badge>}
                  </div>
                  <div className="xs faint photo-meta"><span className="photo-name" title={im.name}>{im.name}</span>{im.added_at ? <span style={{ flex: "none" }}>added {new Date(im.added_at * 1000).toLocaleTimeString("en-GB")}</span> : null}</div>
                  {im.phase !== "staged" && <div className="xs faint">{["waiting_for_quota", "waiting_for_provider", "retrying", "failed"].includes(im.phase) ? (im.phase === "failed" ? "The photo is kept. Use Try again." : "The photo is kept and will be analysed automatically. No need to add it again.") : "Sent for analysis: it can't be replaced or removed any more."}</div>}
                  {im.error && im.phase !== "done" && <div className="xs" style={{ color: "var(--err)" }}>{im.error}</div>}
                  {im.phase === "done" && <div className="xs muted photo-sum">{im.description || "Nothing readable"}{im.uncertain.length ? ` · ${im.uncertain.length} unclear` : ""}</div>}
                  <div className="photo-actions">
                    {im.phase === "staged" && <>
                      <Button size="sm" disabled={busy === im.id} onClick={() => act(im.id, () => api.analyzeImage(im.id), "Photo sent for analysis")}><Send size={13} /> Analyze now</Button>
                      <Button size="sm" variant="ghost" disabled={busy === im.id} onClick={() => replace(im)}><RefreshCw size={13} /> Replace</Button>
                      <Button size="sm" variant="ghost" disabled={busy === im.id} onClick={() => act(im.id, () => api.removeImage(im.id), "Photo removed")}><Trash2 size={13} /> Remove</Button>
                    </>}
                    {im.phase === "failed" && <Button size="sm" disabled={busy === im.id} onClick={() => act(im.id, () => api.retryImage(im.id), "Photo queued again")}><RefreshCw size={13} /> Try again</Button>}
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}
      {picked && (
        <Modal title={`Photo at ${fmtClock(picked.at_s)}`} onClose={() => setOpen(null)} actions={<Button variant="primary" onClick={() => setOpen(null)}>Close</Button>}>
          <div style={{ maxHeight: "62vh", overflowY: "auto", display: "grid", gap: 10 }}>
            <img src={imageUrl(picked.id, picked.added_at)} alt="Lecture photo" style={{ maxWidth: "100%", borderRadius: 8 }} />
            <PhotoResult im={picked} />
          </div>
        </Modal>
      )}
    </Card>
  );
}
