import { useCallback, useEffect, useRef, useState } from "react";
import { CheckCircle2, ChevronDown, FileText, Image as ImageIcon, ListTree, MessageSquare, Mic, MicOff, MoreHorizontal, NotebookText, PanelLeftClose, PanelLeftOpen, PanelRightClose, PanelRightOpen, RefreshCw, ScrollText, Square, Triangle, Workflow } from "lucide-react";
import { api } from "../api";
import type { Block, Course, TraceTask } from "../types";
import { Badge, Button, Card, Dot, Empty, Field, Modal, Segmented, fmtClock, relTime, usePoll, useToast } from "../ui";
import { BlockBody } from "../RichNote";
import { PhotoPanel } from "../PhotoPanel";
import { AgentCenter } from "../AgentCenter";
import { ChatPanel } from "../ChatPanel";
import { UsagePanel } from "../UsagePanel";

export function LessonScreen({ course, sessionId, onStarted, onOpenNotes }: {
  course: Course; sessionId: string | null; onStarted: (sid: string) => void; onOpenNotes: (sid: string) => void;
}) {
  return sessionId ? <Live sid={sessionId} course={course} onOpenNotes={onOpenNotes} /> : <Setup course={course} onStarted={onStarted} />;
}

// ------------------------------------------------------------------ setup
function Setup({ course, onStarted }: { course: Course; onStarted: (sid: string) => void }) {
  const toast = useToast();
  const devices = usePoll(api.devices, 15000, []);
  const materials = usePoll(() => api.materials(course.id), 8000, [course.id]);
  const [title, setTitle] = useState(`Lecture – ${new Date().toLocaleDateString("en-GB", { day: "2-digit", month: "short" })}`);
  const [level, setLevel] = useState<number | null>(null);
  const [testing, setTesting] = useState(false);
  const [starting, setStarting] = useState(false);
  const [micError, setMicError] = useState<string | null>(null);

  const test = async () => {
    setTesting(true); setMicError(null);
    try { for (let i = 0; i < 4; i++) setLevel((await api.level()).peak); }
    catch (e) { setLevel(null); setMicError(e instanceof Error ? e.message : "Microphone unavailable"); }
    setTesting(false);
  };
  const start = async () => {
    setStarting(true);
    try { onStarted((await api.startLesson(course.id, title.trim())).id); }
    catch (e) { toast("err", e instanceof Error ? e.message : "Could not start the lesson"); setStarting(false); }
  };
  const noDevice = devices.error !== null || devices.data?.devices.length === 0;
  return (
    <div className="page">
      <div className="page-inner" style={{ maxWidth: 760 }}>
        <div className="page-head"><div><h1 className="page-title">New lesson</h1><p className="page-sub">{course.name}</p></div></div>
        <div className="stack">
          <Card title="Lesson">
            <Field label="Title"><input className="input" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Lecture title" /></Field>
            <div className="small muted" style={{ marginTop: 12 }}>
              {materials.data === null ? "Checking course materials…" : materials.data.length ? `${materials.data.length} imported ${materials.data.length === 1 ? "file" : "files"} will be used as context.` : "No materials imported for this course. You can add them from the course page."}
            </div>
          </Card>
          <Card title="Microphone" icon={<Mic size={15} />}>
            <div className="row" style={{ alignItems: "flex-end" }}>
              <div style={{ flex: 1 }}>
                <Field label="Recording device">
                  <select className="select" value={devices.data?.selected ?? ""} disabled={noDevice} onChange={async (e) => { await api.setDevice(e.target.value === "" ? null : Number(e.target.value)); devices.reload(); }}>
                    <option value="">System default</option>
                    {devices.data?.devices.map((d) => <option key={d.index} value={d.index}>{d.name}</option>)}
                  </select>
                </Field>
              </div>
              <Button onClick={test} busy={testing} disabled={noDevice}>Test microphone</Button>
            </div>
            <div className="meter" style={{ marginTop: 14 }}><div style={{ width: `${Math.min(100, (level ?? 0) * 140)}%`, background: (level ?? 0) > 0.9 ? "var(--warn)" : undefined }} /></div>
            <div className="xs faint" style={{ marginTop: 6 }}>
              {micError ?? (noDevice ? "No recording device was found." : level === null ? "Speak normally while testing; the bar should move." : level < 0.02 ? "Almost no signal. Check the selected device and its volume." : "Microphone signal detected.")}
            </div>
          </Card>
          <div className="row" style={{ justifyContent: "flex-end" }}>
            <Button variant="primary" size="lg" onClick={start} busy={starting} disabled={noDevice}><Triangle size={14} fill="currentColor" style={{ transform: "rotate(90deg)" }} />Start lesson</Button>
          </div>
        </div>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ live workspace
function useWidth<T extends HTMLElement>() {
  const [el, setEl] = useState<T | null>(null);   // callback ref: the element appears only after the lesson status has loaded
  const [w, setW] = useState(1400);
  useEffect(() => { if (!el) return; const ro = new ResizeObserver(() => setW(el.clientWidth)); ro.observe(el); setW(el.clientWidth); return () => ro.disconnect(); }, [el]);
  return [setEl, w] as const;
}

/** Bars driven by the real microphone peak reported by the recorder (GET /sessions/{sid}/level, every 250 ms). Flat when not recording. */
function Waveform({ sid, recording }: { sid: string; recording: boolean }) {
  const N = 28;
  const [bars, setBars] = useState<number[]>(() => Array(N).fill(0));
  const [ok, setOk] = useState(true);
  useEffect(() => {
    if (!recording) { setBars(Array(N).fill(0)); return; }
    let alive = true;
    const id = setInterval(async () => {
      try { const r = await api.liveLevel(sid); if (alive) { setOk(true); setBars((b) => [...b.slice(1), Math.min(1, Math.sqrt(r.level ?? 0) * 1.25)]); } }
      catch { if (alive) setOk(false); }
    }, 250);
    return () => { alive = false; clearInterval(id); };
  }, [sid, recording]);
  const silent = recording && bars.slice(-24).every((v) => v < 0.02);
  return (
    <div className={`wave ${recording ? "on" : ""}`} role="img" aria-label={recording ? (silent ? "Microphone active, no signal" : "Microphone level") : "Microphone off"} title={!ok ? "Level unavailable" : silent ? "No microphone signal for the last few seconds" : undefined}>
      {bars.map((v, i) => <i key={i} style={{ transform: `scaleY(${Math.max(0.08, v)})` }} />)}
    </div>
  );
}

const TASK_TITLE: Record<string, string> = { stt: "Audio block transcribed", notes: "Notes updated", vision: "Photo read", document: "Document read", quality: "Quality review", correction: "Section corrected", chat: "Assistant answered", finalize: "Final pass", complete: "Lesson closed" };
function Events({ tasks }: { tasks: TraceTask[] }) {
  const ev = tasks.filter((t) => t.state === "done" || t.state === "failed").slice(0, 12);
  if (!ev.length) return <div className="small faint">Events appear here as the agents finish work.</div>;
  return <ol className="timeline">{ev.map((t) => (
    <li key={t.id}><span className={`tl-dot ${t.state === "failed" ? "notes_edited" : "notes_updated"}`} />
      <div className="tl-body"><div className="small">{TASK_TITLE[t.kind] ?? t.kind}{t.state === "failed" ? " failed" : ""}</div><div className="xs faint truncate">Task #{t.id}{t.model ? ` · ${t.model}` : ""}</div></div>
      <span className="xs faint tnum">{t.finished_at ? relTime(t.finished_at) : ""}</span></li>
  ))}</ol>;
}

type Pane = "notes" | "sources" | "agents" | "chat";

function Live({ sid, course, onOpenNotes }: { sid: string; course: Course; onOpenNotes: (sid: string) => void }) {
  const toast = useToast();
  const status = usePoll(() => api.session(sid), 1000, [sid]);
  const s = status.data;
  const active = s ? ["recording", "stopping", "processing", "reviewing"].includes(s.state) : true;
  const transcript = usePoll(() => api.transcript(sid), 2500, [sid], active);
  const notes = usePoll(() => api.notes(sid), 3500, [sid], active);
  const images = usePoll(() => api.images(sid), 2500, [sid]);
  const trace = usePoll(() => api.trace(sid), 3000, [sid]);
  const materials = usePoll(() => api.materials(course.id), 20000, [course.id]);
  const [confirm, setConfirm] = useState(false);
  const [over, setOver] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [menu, setMenu] = useState(false);
  const [leftOpen, setLeft] = useState(true);
  const [rightOpen, setRight] = useState(true);
  const [pane, setPane] = useState<Pane>("notes");
  const [wsRef, width] = useWidth<HTMLDivElement>();
  const narrow = width < 940;

  // timer: interpolates between the 1-second polls
  const base = useRef({ at: performance.now(), seconds: 0 });
  const [, force] = useState(0);
  useEffect(() => { if (s) base.current = { at: performance.now(), seconds: s.recorded_seconds }; }, [s]);
  const recordingNow = s?.state === "recording";
  useEffect(() => { if (!recordingNow) return; const id = setInterval(() => force((x) => x + 1), 250); return () => clearInterval(id); }, [recordingNow]);
  const elapsed = s ? (s.state === "recording" ? base.current.seconds + (performance.now() - base.current.at) / 1000 : s.recorded_seconds) : 0;

  const addPaths = useCallback(async (paths: string[]) => {
    for (const p of paths) {
      try { await api.addImagePath(sid, p); toast("ok", "Photo added at the current lesson time"); }
      catch (e) { toast("err", e instanceof Error ? e.message : "Could not add the photo"); }
    }
    images.reload();
  }, [sid, toast, images]);
  const pickPhoto = useCallback(async () => { if (window.ua) addPaths(await window.ua.pickFiles("images")); }, [addPaths]);

  useEffect(() => {
    // paste an image (Ctrl+V) and open the picker (Ctrl+Shift+P); pastes inside the assistant belong to the assistant
    const onPaste = async (e: ClipboardEvent) => {
      if ((e.target as HTMLElement | null)?.closest?.("[data-chat]")) return;
      const item = Array.from(e.clipboardData?.items ?? []).find((i) => i.type.startsWith("image/"));
      if (!item || s?.state !== "recording") return;
      const file = item.getAsFile();
      if (!file) return;
      const b64 = await new Promise<string>((res) => { const r = new FileReader(); r.onload = () => res(String(r.result).split(",")[1]); r.readAsDataURL(file); });
      try { await api.addImageData(sid, b64, ".png"); toast("ok", "Pasted image added"); images.reload(); }
      catch (err) { toast("err", err instanceof Error ? err.message : "Could not add the image"); }
    };
    const onKey = (e: KeyboardEvent) => { if (e.ctrlKey && e.shiftKey && e.key.toLowerCase() === "p" && s?.state === "recording") { e.preventDefault(); pickPhoto(); } };
    window.addEventListener("paste", onPaste);
    window.addEventListener("keydown", onKey);
    return () => { window.removeEventListener("paste", onPaste); window.removeEventListener("keydown", onKey); };
  }, [sid, s?.state, toast, images, pickPhoto]);

  // note blocks: new blocks fade in, updated blocks flash once; nothing animates on first load
  const seen = useRef<Map<string, string> | null>(null);
  const flash = useRef<Map<string, "new" | "upd">>(new Map());
  const blocks = notes.data?.blocks ?? [];
  if (seen.current === null && notes.data) seen.current = new Map(blocks.map((b: Block) => [b.id, b.markdown + JSON.stringify(b.elements)]));
  else if (seen.current) for (const b of blocks) {
    const sig = b.markdown + JSON.stringify(b.elements), prev = seen.current.get(b.id);
    if (prev === undefined) flash.current.set(b.id, "new"); else if (prev !== sig) flash.current.set(b.id, "upd");
    seen.current.set(b.id, sig);
  }
  const trCount = useRef<number | null>(null);
  const segs = transcript.data?.segments ?? [];
  if (trCount.current === null && transcript.data) trCount.current = segs.length;
  const notesRef = useRef<HTMLDivElement>(null);
  const nearBottom = useRef(true);
  useEffect(() => { const el = notesRef.current; if (el && nearBottom.current && recordingNow) el.scrollTop = el.scrollHeight; }, [blocks.length, recordingNow]);

  const stop = async () => {
    setConfirm(false); setStopping(true);
    try { await api.stopLesson(sid); status.reload(); }
    catch (e) { toast("err", e instanceof Error ? e.message : "Could not stop the lesson"); }
    setStopping(false);
  };

  if (!s) return <div className="splash"><div className="spinner" /></div>;
  const recording = s.state === "recording";
  const finished = s.state === "completed";
  const waiting = Object.values(s.agents).find((a) => a.state === "waiting" && a.last_error)?.last_error;
  const writing = s.agents.writing.state === "working";
  const done = s.chunks.done ?? 0, pending = s.chunks.pending ?? 0, failed = s.chunks.failed ?? 0;

  const left = (
    <div className="panel-scroll stack" style={{ gap: "var(--s-4)" }}>
      <Card title="Lesson" icon={<ListTree size={15} />}>
        <div className="kv"><span>Topic</span><span className="truncate" style={{ maxWidth: 170 }}>{s.topic || "not detected yet"}</span><span>Notes version</span><span>{notes.data?.version ?? "–"}</span><span>Audio blocks</span><span>{done} done{pending ? ` · ${pending} waiting` : ""}</span></div>
        {failed > 0 && <div className="callout err small" style={{ marginTop: 10 }}>{failed} audio {failed === 1 ? "block is" : "blocks are"} not transcribed. The notes mark these parts as gaps; the original audio is safe.</div>}
      </Card>
      <Card title="Live transcript" icon={<ScrollText size={15} />} className="selectable">
        <div className="transcript">
          {segs.length ? segs.map((g, i) => (
            <div key={i} className={`tr-seg ${trCount.current !== null && i >= trCount.current ? "enter" : ""}`}>
              <span className="ts">{fmtClock(g.start_s).slice(3)}</span>{g.text}{g.is_mock ? <Badge tone="mock">test</Badge> : null}
            </div>
          )) : <span className="faint">{recording ? "Listening. Text appears here as each audio block is transcribed (about every 45 seconds)." : "No transcribed text."}</span>}
          {pending > 0 && <div className="tr-pending xs"><span className="dot work" />{pending} audio {pending === 1 ? "block is" : "blocks are"} waiting to be transcribed</div>}
        </div>
      </Card>
      <PhotoPanel images={images.data} recording={recording} over={over} onChange={images.reload} onAddPhoto={pickPhoto} />
      <Card title="Materials" icon={<FileText size={15} />}>
        {materials.data?.length ? materials.data.map((m) => <div key={m.id} className="xs row" style={{ padding: "5px 0", gap: 8 }}><FileText size={13} className="faint" /><span className="truncate">{m.name}</span></div>) : <div className="small faint">No materials imported for this course.</div>}
      </Card>
      <Card title="Events" icon={<ImageIcon size={15} />}><Events tasks={trace.data?.tasks ?? []} /></Card>
    </div>
  );

  const center = (
    <section className="canvas card flush selectable" aria-label="Live notes">
      <div className="canvas-head"><NotebookText size={15} /><span>Live notes</span>
        {writing && <Badge tone="info"><span className="dot work" />Writing Agent is updating</Badge>}
        <span className="spacer" />{notes.data && <span className="xs faint">version {notes.data.version}</span>}</div>
      <div className="canvas-body panel-scroll" ref={notesRef} onScroll={(e) => { const el = e.currentTarget; nearBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80; }}>
        {blocks.length > 0 ? blocks.map((b) => (
          <article key={b.id} className={`lb ${flash.current.get(b.id) === "new" ? "enter" : ""} ${flash.current.get(b.id) === "upd" ? "upd" : ""}`} onAnimationEnd={() => flash.current.delete(b.id)}>
            <h3>{b.heading}</h3><BlockBody sid={sid} block={b} />
          </article>
        )) : <Empty icon={<Mic size={22} />} title="Notes will appear here">{recording ? "The first update arrives a few minutes into the lesson. You can keep this window in the background." : "No notes were produced for this lesson."}</Empty>}
      </div>
    </section>
  );

  const right = (
    <div className="right-col">
      <Card className="ac-card flush"><AgentCenter sid={sid} status={s} compact={width < 1300} /></Card>
      <Card className="chat-card flush"><ChatPanel sid={sid} onPhotosChanged={images.reload} /></Card>
      <Card className="ac-card flush"><UsagePanel sid={sid} /></Card>
    </div>
  );

  return (
    <div className="ws" ref={wsRef}
      onDragOver={(e) => { if (recording && e.dataTransfer.types.includes("Files")) { e.preventDefault(); setOver(true); } }} onDragLeave={() => setOver(false)}
      onDrop={(e) => { e.preventDefault(); setOver(false); if (recording && window.ua) addPaths(Array.from(e.dataTransfer.files).map((f) => window.ua!.pathForFile(f)).filter(Boolean)); }}>
      <header className="ws-bar">
        <div style={{ minWidth: 0 }}>
          <div className="xs faint truncate">{course.name}</div>
          <div className="ws-title truncate">{s.title || "Untitled lesson"}</div>
        </div>
        <span className="spacer" />
        <div className={`rec-state ${recording ? "on" : ""}`}>
          {recording ? <><span className="rec-ring"><Dot tone="rec" /></span><b>REC</b></> : finished ? <Badge tone="ok"><CheckCircle2 size={13} />Completed</Badge> : <><div className="spinner" /><span className="small muted">{s.state === "reviewing" ? "Final review" : "Finishing"}</span></>}
          <Waveform sid={sid} recording={recording} />
          <span className="xs mic">{recording ? <><Mic size={13} />Microphone on</> : <><MicOff size={13} />Microphone off</>}</span>
        </div>
        <div className="timer" aria-label="Lesson time">{fmtClock(elapsed)}</div>
        {recording && <Button variant="danger" size="lg" busy={stopping} onClick={() => setConfirm(true)}><Square size={14} fill="currentColor" />Stop</Button>}
        {finished && <Button variant="primary" size="lg" onClick={() => onOpenNotes(sid)}>Open notes</Button>}
        {!narrow && <>
          <Button variant="ghost" size="icon" aria-label={leftOpen ? "Hide left panel" : "Show left panel"} title="Lesson sources panel" onClick={() => setLeft(!leftOpen)}>{leftOpen ? <PanelLeftClose size={17} /> : <PanelLeftOpen size={17} />}</Button>
          <Button variant="ghost" size="icon" aria-label={rightOpen ? "Hide right panel" : "Show right panel"} title="Agents and assistant panel" onClick={() => setRight(!rightOpen)}>{rightOpen ? <PanelRightClose size={17} /> : <PanelRightOpen size={17} />}</Button>
        </>}
        <div className="menu-wrap">
          <Button variant="ghost" size="icon" aria-label="More actions" aria-expanded={menu} onClick={() => setMenu(!menu)}><MoreHorizontal size={18} /></Button>
          {menu && <div className="menu" onMouseLeave={() => setMenu(false)}>
            <button onClick={() => { setMenu(false); onOpenNotes(sid); }}><NotebookText size={14} />Open notes editor</button>
            <button disabled={!recording} onClick={async () => { setMenu(false); try { await api.refreshNotes(sid); toast("ok", "A notes update was queued"); } catch (e) { toast("err", e instanceof Error ? e.message : "Could not queue the update"); } }}><RefreshCw size={14} />Update notes now</button>
          </div>}
        </div>
      </header>

      <div className="ws-alerts">
        {(s.phases?.length ?? 0) > 0 && <div className="row wrap" style={{ gap: 8 }} aria-label="What the app is doing now" aria-live="polite">{s.phases!.map((p) => <Badge key={p.id} tone={p.id === "waiting_for_quota" ? "warn" : p.id === "listening" ? "ok" : "info"}>{p.label}</Badge>)}</div>}
        {s.recording_error && <div className="callout err"><span>Recording problem: {s.recording_error}. The audio recorded so far is safe on disk.</span></div>}
        {s.mock_used && <div className="callout"><Badge tone="mock">MOCK</Badge><span>Fake test providers produced part of this lesson. These notes are not real AI output.</span></div>}
        {(waiting || s.wait_label) && recording && <div className="callout"><span>{s.wait_label ?? "Waiting for an AI provider"}{waiting ? `: ${waiting}` : ""}. Recording continues and the work will resume automatically.</span></div>}
        {!recording && !finished && <div className="callout"><span>{s.wait_label ? `Recording stopped and the audio is saved. ${s.wait_label}: the lesson stays unfinished until transcription and notes are complete, and resumes automatically.` : "Recording stopped. Finishing transcription, final notes and review. You can leave this screen; progress continues in the background."}</span></div>}
      </div>

      {narrow ? (
        <div className="ws-narrow">
          <Segmented<Pane> label="Workspace panels" value={pane} onChange={setPane} options={[
            { id: "notes", label: <><NotebookText size={14} />Notes</> }, { id: "sources", label: <><ScrollText size={14} />Transcript & photos</> },
            { id: "agents", label: <><Workflow size={14} />Agents</> }, { id: "chat", label: <><MessageSquare size={14} />Assistant</> }]} />
          <div className="ws-single">
            {pane === "notes" && center}
            {pane === "sources" && left}
            {pane === "agents" && <div className="panel-scroll stack"><Card className="ac-card flush"><AgentCenter sid={sid} status={s} /></Card><Card className="ac-card flush"><UsagePanel sid={sid} /></Card></div>}
            {pane === "chat" && <Card className="chat-card flush" style={{ height: "100%" }}><ChatPanel sid={sid} onPhotosChanged={images.reload} /></Card>}
          </div>
        </div>
      ) : (
        <div className="ws-body" style={{ gridTemplateColumns: `${leftOpen ? "minmax(250px, 300px)" : "0px"} minmax(0, 1fr) ${rightOpen ? "minmax(320px, 380px)" : "0px"}` }}>
          <aside className={`ws-side ${leftOpen ? "" : "closed"}`} aria-hidden={!leftOpen}>{left}</aside>
          <div className="ws-center">{center}</div>
          <aside className={`ws-side ${rightOpen ? "" : "closed"}`} aria-hidden={!rightOpen}>{right}</aside>
        </div>
      )}
      <span className="sr-only"><ChevronDown size={1} /></span>

      {confirm && (
        <Modal title="Stop the lesson?" onClose={() => setConfirm(false)}
          actions={<><Button variant="ghost" onClick={() => setConfirm(false)}>Keep recording</Button><Button variant="danger" onClick={stop}>Stop and finish</Button></>}>
          <p className="muted" style={{ margin: 0 }}>Recording ends. The notes are completed and reviewed in the background. The original audio stays on this computer.
            {(() => { const n = images.data?.filter((i) => i.phase === "staged").length ?? 0; return n > 0 ? ` ${n} ${n === 1 ? "photo is" : "photos are"} still waiting: ${n === 1 ? "it" : "they"} will be sent for analysis now.` : ""; })()}</p>
        </Modal>
      )}
    </div>
  );
}

