import { useEffect, useRef, useState } from "react";
import { AlertTriangle, ArrowLeft, ChevronDown, ChevronRight, Copy, Download, FolderOpen, Lock, Pencil, Plus, Redo2, Sparkles, Undo2 } from "lucide-react";
import { ApiError, api } from "../api";
import { ElementsEditor } from "../ElementsEditor";
import type { Block, RichElement } from "../types";
import { BlockBody, subHeadings } from "../RichNote";
import { getPrefs } from "../prefs";
import { Badge, Button, Card, Empty, Field, Modal, fmtClock, usePoll, useToast } from "../ui";

export function NotesEditor({ sid, onBack }: { sid: string; onBack: () => void }) {
  const toast = useToast();
  const status = usePoll(() => api.session(sid), 3000, [sid]);
  const live = status.data ? status.data.state !== "completed" && status.data.state !== "interrupted" : true;
  const notes = usePoll(() => api.notes(sid), live ? 3000 : 15000, [sid]);
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [saveState, setSaveState] = useState<"" | "saving" | "saved" | "error">("");
  const [adding, setAdding] = useState(false);
  const [folded, setFolded] = useState<Set<string>>(new Set());
  const [newHeading, setNewHeading] = useState("");
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const refs = useRef<Record<string, HTMLElement | null>>({});

  const blocks = notes.data?.blocks ?? [];
  const mock = blocks.some((b) => b.is_mock);
  // preference (Settings → Appearance): open the notes with every section collapsed. Applied once per opened note.
  const foldApplied = useRef(false);
  useEffect(() => {
    if (foldApplied.current || !notes.data) return;
    foldApplied.current = true;
    if (getPrefs().notesFolded) setFolded(new Set(notes.data.blocks.map((b) => b.id)));
  }, [notes.data]);

  // autosave: 800 ms after the last keystroke
  const change = (id: string, text: string) => {
    setDraft(text);
    setSaveState("saving");
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(async () => {
      try { await api.editBlock(sid, id, text); setSaveState("saved"); notes.reload(); }
      catch { setSaveState("error"); }
    }, 800);
  };
  useEffect(() => () => { if (timer.current) clearTimeout(timer.current); }, []);

  // structured sections: every element keeps its type; autosave sends the whole element list (the backend validates all or nothing)
  const [els, setEls] = useState<RichElement[] | null>(null);
  const [head, setHead] = useState("");
  const [errs, setErrs] = useState<Record<number, string>>({});
  const [saveMsg, setSaveMsg] = useState("");
  const [flat, setFlat] = useState<Block | null>(null);
  const elsRef = useRef<RichElement[] | null>(null);
  const hist = useRef<{ past: RichElement[][]; future: RichElement[][]; t: number }>({ past: [], future: [], t: 0 });

  const saveEls = async (id: string, next: RichElement[], heading: string) => {
    try {
      await api.editElements(sid, id, next, heading.trim() || undefined);
      setErrs({}); setSaveMsg(""); setSaveState("saved"); notes.reload();
      return true;
    } catch (e) {
      setErrs(e instanceof ApiError ? Object.fromEntries(e.errors.filter((x) => x.index >= 0).map((x) => [x.index, x.why])) : {});
      setSaveMsg(e instanceof Error ? e.message : "Not saved"); setSaveState("error");
      return false;
    }
  };
  const schedule = (id: string, next: RichElement[], heading: string) => {
    setSaveState("saving");
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => { timer.current = null; void saveEls(id, next, heading); }, 800);
  };
  const changeEls = (id: string, next: RichElement[], record = true) => {
    const h = hist.current;
    if (record && elsRef.current && Date.now() - h.t > 700) { h.past.push(elsRef.current); h.future = []; }
    h.t = Date.now();
    elsRef.current = next; setEls(next); schedule(id, next, head);
  };
  const step = (id: string, from: "past" | "future", to: "past" | "future") => {
    const h = hist.current; const s = h[from].pop();
    if (!s || !elsRef.current) return;
    h[to].push(elsRef.current); h.t = 0;
    elsRef.current = s; setEls(s); setErrs({}); schedule(id, s, head);
  };

  const startEdit = (b: Block) => {
    setEditing(b.id); setDraft(b.markdown); setSaveState(""); setErrs({}); setSaveMsg("");
    hist.current = { past: [], future: [], t: 0 };
    const start = b.elements ? structuredClone(b.elements) : null;
    elsRef.current = start; setEls(start); setHead(b.heading);
  };
  const finishEdit = async () => {
    if (editing && els) {
      if (timer.current) {
        clearTimeout(timer.current); timer.current = null;
        if (!(await saveEls(editing, els, head))) { toast("err", "Not saved: fix the highlighted elements, or discard the unsaved changes."); return; }
      } else if (saveState === "error") { toast("err", "Not saved: fix the highlighted elements, or discard the unsaved changes."); return; }
    } else if (timer.current) {
      clearTimeout(timer.current); timer.current = null;
      if (editing) { try { await api.editBlock(sid, editing, draft); } catch { toast("err", "Your last edit could not be saved"); } }
    }
    setEditing(null); setEls(null); elsRef.current = null;
    notes.reload();
  };
  const discard = () => { if (timer.current) { clearTimeout(timer.current); timer.current = null; } setEditing(null); setEls(null); elsRef.current = null; setErrs({}); notes.reload(); };
  const flatten = async () => {
    if (!flat) return;
    try { await api.editBlock(sid, flat.id, flat.markdown, true); setFlat(null); setEls(null); elsRef.current = null; await notes.reload(); setDraft(flat.markdown); setSaveState(""); toast("info", "Section converted to plain text. The previous structured version stays in the history."); }
    catch (e) { toast("err", e instanceof Error ? e.message : "Could not convert the section"); }
  };

  const exportMd = async () => {
    const { markdown, assets, binary_assets } = await api.exportBundle(sid);   // SVG + PNG for graphs/diagrams, original photographs: all next to the .md
    const name = `${(status.data?.title || "lecture-notes").replace(/[^\w\- ]+/g, "").trim().replace(/\s+/g, "-")}.md`;
    const n = Object.keys(assets).length + Object.keys(binary_assets).length;
    if (window.ua) { const p = await window.ua.saveMarkdown(name, markdown, assets, binary_assets); if (p) toast("ok", `Saved ${p}${n ? ` and ${n} image file(s) in a folder next to it` : ""}`); }
  };
  const copy = async () => { const t = await api.exportMarkdown(sid); await window.ua?.copyText(t); toast("ok", "Markdown copied to the clipboard"); };
  const reveal = async () => { const { path } = await api.exportFile(sid); await window.ua?.reveal(path); };

  const addBlock = async () => {
    try { const { id } = await api.addBlock(sid, newHeading.trim(), "Write here…"); setAdding(false); setNewHeading(""); await notes.reload(); setEditing(id); setDraft("Write here…"); }
    catch (e) { toast("err", e instanceof Error ? e.message : "Could not add the section"); }
  };

  return (
    <div className="page">
      <div className="page-inner">
        <div className="page-head">
          <div>
            <Button variant="ghost" size="sm" onClick={onBack} style={{ marginLeft: -10, marginBottom: 6 }}><ArrowLeft size={15} />Back</Button>
            <h1 className="page-title">{status.data?.title || "Lecture notes"}</h1>
            <p className="page-sub">
              {status.data ? `${fmtClock(status.data.recorded_seconds)} recorded · ${blocks.length} ${blocks.length === 1 ? "section" : "sections"}` : ""}
              {live && status.data ? " · updating" : ""}
            </p>
          </div>
          <div className="row wrap">
            {mock && <Badge tone="mock">MOCK notes</Badge>}
            <Button size="sm" onClick={() => api.refreshNotes(sid).then(() => toast("info", "Notes update queued"))} disabled={!live}><Sparkles size={15} />Update now</Button>
            <Button size="sm" onClick={copy}><Copy size={15} />Copy</Button>
            <Button size="sm" onClick={reveal}><FolderOpen size={15} />Show file</Button>
            <Button size="sm" variant="primary" onClick={exportMd}><Download size={15} />Save .md</Button>
          </div>
        </div>

        {(notes.data?.gaps.length ?? 0) > 0 && (
          <div className="callout err" style={{ marginBottom: 16 }}>
            <AlertTriangle size={17} color="var(--err)" style={{ flex: "none", marginTop: 2 }} />
            <div>Some audio could not be transcribed, so the notes may be incomplete at: {notes.data!.gaps.map(([a, b]) => `${fmtClock(a)}–${fmtClock(b)}`).join(", ")}. The original recording is intact.</div>
          </div>
        )}

        {blocks.length === 0 ? (
          <Card><Empty icon={<Pencil size={20} />} title="No notes yet">Notes are written while the lesson is recorded and finalised when you press STOP.</Empty></Card>
        ) : (
          <div className="notes-layout">
            <nav className="outline" aria-label="Outline">
              {blocks.map((b) => (
                <div key={b.id} style={{ display: "contents" }}>
                  <a onClick={() => refs.current[b.id]?.scrollIntoView({ behavior: "smooth", block: "start" })}>{b.heading}</a>
                  {!folded.has(b.id) && subHeadings(b).map((h) => <a key={h.id} className="sub" onClick={() => document.getElementById(h.id)?.scrollIntoView({ behavior: "smooth", block: "start" })}>{h.text}</a>)}
                </div>
              ))}
              <Button variant="ghost" size="sm" onClick={() => setAdding(true)} style={{ justifyContent: "flex-start", marginTop: 8 }}><Plus size={14} />Add section</Button>
            </nav>
            <div>
              {blocks.map((b) => {
                const flagged = notes.data?.findings.filter((f) => f.block_id === b.id) ?? [];
                const isEditing = editing === b.id;
                return (
                  <article key={b.id} ref={(el) => { refs.current[b.id] = el; }} className={`block ${b.uncertain || flagged.length ? "flag" : ""}`}>
                    <div className="block-head">
                      <button className="block-fold" aria-expanded={!folded.has(b.id)} aria-label={folded.has(b.id) ? "Expand section" : "Collapse section"}
                        onClick={() => setFolded((f) => { const x = new Set(f); x.has(b.id) ? x.delete(b.id) : x.add(b.id); return x; })}>{folded.has(b.id) ? <ChevronRight size={17} /> : <ChevronDown size={17} />}</button>
                      <h2>{b.heading}</h2>
                      {b.uncertain ? <Badge tone="warn"><AlertTriangle size={12} />Uncertain</Badge> : null}
                      {b.origin === "user" && <Badge><Lock size={11} />Yours</Badge>}
                      {isEditing ? (
                        <>
                          <span className="xs faint" aria-live="polite">{saveState === "saving" ? "Saving…" : saveState === "saved" ? "Saved" : saveState === "error" ? "Not saved" : ""}</span>
                          {saveState === "error" && els && <Button size="sm" variant="ghost" onClick={discard}>Discard unsaved</Button>}
                          <Button size="sm" variant="primary" onClick={finishEdit}>Done</Button>
                        </>
                      ) : <Button size="sm" variant="ghost" onClick={() => startEdit(b)}><Pencil size={14} />Edit</Button>}
                    </div>
                    {folded.has(b.id) && !isEditing ? null : isEditing ? (
                      <>
                        {b.elements && els ? (
                          <>
                            <div className="ee-bar">
                              <input className="input" aria-label="Section title" value={head} onChange={(e) => { setHead(e.target.value); schedule(b.id, els, e.target.value); }} />
                              <Button size="sm" onClick={() => step(b.id, "past", "future")} disabled={!hist.current.past.length} title="Undo the last structural or text change"><Undo2 size={14} />Undo</Button>
                              <Button size="sm" onClick={() => step(b.id, "future", "past")} disabled={!hist.current.future.length}><Redo2 size={14} />Redo</Button>
                              <Button size="sm" variant="ghost" onClick={() => setFlat(b)}>Convert to plain text…</Button>
                            </div>
                            {saveState === "error" && <div className="callout err" style={{ marginBottom: 8 }}><AlertTriangle size={16} color="var(--err)" style={{ flex: "none", marginTop: 2 }} /><span>{saveMsg} Your earlier saved version is unchanged.</span></div>}
                            <ElementsEditor elements={els} errors={errs} onChange={(n) => changeEls(b.id, n)} />
                            <div className="xs faint" style={{ marginTop: 6 }}>Every element keeps its type and data. Graph points from formulas and diagram layouts are recalculated when saved. Once you edit a section, the AI will never overwrite it.</div>
                          </>
                        ) : (
                          <>
                            <textarea className="textarea" style={{ width: "100%", minHeight: 220 }} value={draft} autoFocus spellCheck={false} onChange={(e) => change(b.id, e.target.value)} />
                            <div className="xs faint" style={{ marginTop: 6 }}>Markdown and LaTeX ($…$, $$…$$). Once you edit a section, the AI will never overwrite it.</div>
                          </>
                        )}
                      </>
                    ) : <BlockBody sid={sid} block={b} />}
                    {b.uncertain && !isEditing ? <div className="callout" style={{ marginTop: 14 }}><span>The model could not fully reconstruct this passage. Check it against the recording.</span></div> : null}
                    {flagged.map((f) => <div key={f.id} className="callout" style={{ marginTop: 10 }}><Badge tone={f.status === "applied" ? "ok" : "warn"}>{f.status === "applied" ? "corrected" : f.kind}</Badge><span>{f.detail}{f.status === "applied" ? " · fixed by the Writing Agent from the transcript" : ""}</span></div>)}
                  </article>
                );
              })}
              {(notes.data?.findings.filter((f) => !f.block_id).length ?? 0) > 0 && (
                <Card title="Review findings" icon={<Sparkles size={15} />}>
                  {notes.data!.findings.filter((f) => !f.block_id).map((f) => <div key={f.id} className="row" style={{ padding: "8px 0", alignItems: "flex-start" }}><Badge tone="warn">{f.kind}</Badge><span className="small">{f.detail}</span></div>)}
                </Card>
              )}
            </div>
          </div>
        )}
      </div>
      {flat && (
        <Modal title="Convert to plain text?" onClose={() => setFlat(null)} actions={<><Button variant="ghost" onClick={() => setFlat(null)}>Keep structure</Button><Button variant="danger" onClick={flatten}>Convert to plain text</Button></>}>
          <p className="small">Graphs, diagrams, tables and formulas in this section will become plain Markdown and stop being interactive. The previous version stays in the history. This is only needed if you want to rewrite the whole section freely.</p>
        </Modal>
      )}
      {adding && (
        <Modal title="Add section" onClose={() => setAdding(false)} actions={<><Button variant="ghost" onClick={() => setAdding(false)}>Cancel</Button><Button variant="primary" disabled={!newHeading.trim()} onClick={addBlock}>Add</Button></>}>
          <Field label="Section title"><input className="input" autoFocus value={newHeading} onChange={(e) => setNewHeading(e.target.value)} onKeyDown={(e) => e.key === "Enter" && newHeading.trim() && addBlock()} /></Field>
        </Modal>
      )}
    </div>
  );
}
