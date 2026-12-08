import { useEffect, useRef, useState } from "react";
import { AlertTriangle, CheckCircle2, ChevronDown, ChevronUp, Hourglass, Network, RefreshCw } from "lucide-react";
import { api } from "./api";
import type { Handoff, SessionStatus, TraceTask } from "./types";
import { Badge, Button, usePoll, useToast } from "./ui";

export type AgentState = "idle" | "active" | "processing" | "waiting" | "completed" | "failed" | "disabled";
type Id = "orchestrator" | "audio" | "vision" | "document" | "context" | "writing" | "applier" | "quality" | "correction" | "assistant";

const DOT = "·";
const ARROW = "→";

/** Identity of every agent: hue, task kinds, and the agent id used by Settings (cfg). The Orchestrator is the hub; the others sit around it in pipeline order.
 *  Hues stay in the cool range so they never collide with the shared state colours (green ok, amber waiting, red failed). */
const META: Record<Id, { name: string; kinds: string[]; cfg: string | null; embedded?: boolean; hue: number; sat: number; what: string }> = {
  orchestrator: { name: "Orchestrator", kinds: [], cfg: null, hue: 215, sat: 8, what: "The hub. It creates, schedules and retries every task and passes each result on by creating the next task. It never calls a model itself." },
  audio: { name: "Audio", kinds: ["stt"], cfg: "audio", hue: 192, sat: 60, what: "Transcribes each recorded audio block with timestamps." },
  vision: { name: "Vision", kinds: ["vision"], cfg: "vision", hue: 206, sat: 62, what: "Reads photos and slides: text, formulas, diagrams, doubts." },
  document: { name: "Document", kinds: ["document"], cfg: "document", hue: 224, sat: 62, what: "Extracts the text of imported PDF/PPTX with page and slide references. No AI model." },
  context: { name: "Context", kinds: ["notes", "correction"], cfg: null, embedded: true, hue: 242, sat: 62, what: "Builds the lesson context for each writing task. Deterministic; runs inside Writing tasks." },
  writing: { name: "Writing", kinds: ["notes"], cfg: "writing", hue: 262, sat: 58, what: "Updates the structured notes from the transcript, photos and materials." },
  applier: { name: "Note Applier", kinds: ["notes", "correction"], cfg: null, embedded: true, hue: 282, sat: 52, what: "The only writer of notes: validates patches and protects sections you edited." },
  quality: { name: "Quality", kinds: ["quality"], cfg: "quality", hue: 302, sat: 52, what: "Reviews the notes against the transcript; never edits them." },
  correction: { name: "Correction", kinds: ["correction"], cfg: "correction", hue: 322, sat: 58, what: "Fixes one flagged section, only when the sources support it." },
  assistant: { name: "Assistant", kinds: ["chat"], cfg: "assistant", hue: 336, sat: 46, what: "Answers your questions about this lesson in the chat. Never writes notes." },
};
const SATELLITES = ["audio", "vision", "document", "context", "writing", "applier", "quality", "correction", "assistant"] as Id[];
const ORDER = ["orchestrator", ...SATELLITES] as Id[];
const WORKERS = SATELLITES.filter((id) => id !== "context" && id !== "applier");
/** Task kind -> the node that owns it. Hand-offs come from the backend as kinds; the screen only draws them. */
const NODE_OF: Record<string, Id> = { stt: "audio", vision: "vision", document: "document", notes: "writing", correction: "correction", quality: "quality", chat: "assistant", finalize: "orchestrator", complete: "orchestrator" };

/** Hub and spokes, in percent of the square drawing area. Nodes are real buttons placed here, so they never shrink below their CSS size. */
const R = 36;
const POS: Record<Id, { x: number; y: number }> = Object.fromEntries([["orchestrator", { x: 50, y: 50 }],
  ...SATELLITES.map((id, i) => { const a = ((-90 + i * 40) * Math.PI) / 180; return [id, { x: +(50 + R * Math.cos(a)).toFixed(2), y: +(50 + R * Math.sin(a)).toFixed(2) }]; })]) as Record<Id, { x: number; y: number }>;

const LABEL: Record<AgentState, string> = { idle: "Idle", active: "Active", processing: "Processing", waiting: "Waiting", completed: "Completed", failed: "Failed", disabled: "Disabled" };
const TONE: Record<AgentState, "ok" | "warn" | "err" | "info" | ""> = { idle: "", active: "info", processing: "info", waiting: "warn", completed: "ok", failed: "err", disabled: "" };

interface Avail { ok: boolean; off: boolean; why: string; models: { display: string; reason: string | null }[] }
interface Part { state: "done" | "running" | "waiting" | "failed" | "skipped"; weight: number }
interface Computed { state: AgentState; detail: string; running?: TraceTask; queued: number; last?: TraceTask; failed?: TraceTask; lastFailed?: TraceTask; progress?: number; parts: Part[] | null; summary: string }

const segState = (t: TraceTask): Part["state"] => (t.state === "done" ? "done" : t.state === "running" ? "running" : t.state === "pending" ? "waiting" : t.state === "failed" ? "failed" : "skipped");

/** The ring of a node: one segment per real task (Orchestrator: one arc per state, sized by the number of tasks). Nothing is drawn for work that does not exist. */
function parts(id: Id, tasks: TraceTask[]): Part[] | null {
  if (META[id].embedded) return null;
  if (id === "orchestrator") {
    const n = (s: TraceTask["state"]) => tasks.filter((t) => t.state === s).length;
    const p: Part[] = [{ state: "done", weight: n("done") }, { state: "running", weight: n("running") }, { state: "waiting", weight: n("pending") }, { state: "failed", weight: n("failed") }];
    return p.filter((x) => x.weight > 0);
  }
  return tasks.filter((t) => META[id].kinds.includes(t.kind)).sort((a, b) => a.id - b.id).slice(-12).map((t) => ({ state: segState(t), weight: 1 }));
}
const sumText = (p: Part[] | null) => {
  if (!p) return "";
  const n = (s: Part["state"]) => p.filter((x) => x.state === s).reduce((a, x) => a + x.weight, 0);
  const bits = [[n("done"), "done"], [n("running"), "running"], [n("waiting"), "waiting"], [n("failed"), "failed"]].filter(([c]) => (c as number) > 0).map(([c, l]) => `${c} ${l}`);
  return bits.join(", ");
};

function compute(id: Id, tasks: TraceTask[], s: SessionStatus, av: Avail, now: number): Computed {
  const done = s.state === "completed" || s.state === "interrupted";
  const pt = parts(id, tasks);
  if (id === "orchestrator") {
    // Only real queue work counts: recording alone is not Orchestrator activity.
    const run = tasks.filter((t) => t.state === "running").length, pend = tasks.filter((t) => t.state === "pending").length, fin = tasks.filter((t) => t.state === "done").length;
    const state: AgentState = run ? "processing" : pend ? "waiting" : done ? "completed" : "idle";
    return { state, detail: tasks.length ? `${run} running ${DOT} ${pend} waiting ${DOT} ${fin} finished` : "No task yet", queued: pend, parts: pt, summary: sumText(pt) };
  }
  const m = META[id];
  const mine = tasks.filter((t) => m.kinds.includes(t.kind));
  // Context and Note Applier are deterministic steps inside Writing/Correction tasks: they have no task of their own and no separate "processing" phase the backend reports, so they never animate.
  const inside = m.embedded ? mine.find((t) => t.state === "running") : undefined;
  const running = m.embedded ? undefined : mine.find((t) => t.state === "running");
  const pending = m.embedded ? [] : mine.filter((t) => t.state === "pending");
  const last = mine.find((t) => t.state === "done");                    // trace is newest first
  const lastFailed = mine.find((t) => t.state === "failed");
  const failed = lastFailed && (!last || (lastFailed.finished_at ?? 0) >= (last.finished_at ?? 0)) ? lastFailed : undefined;
  const finishedAgo = last?.finished_at ? now / 1000 - last.finished_at : Infinity;
  let state: AgentState = "idle", detail = m.embedded ? "Runs inside Writing tasks" : "No work yet";
  if (running) { state = "processing"; detail = `Task #${running.id} running`; }
  else if (av.off) { state = "disabled"; detail = av.why; }
  else if (pending.length) { state = "waiting"; const w = pending.find((t) => t.wait_reason); detail = w ? w.status_label : `${pending.length} queued`; }
  else if (failed) { state = "failed"; detail = failed.last_error ? failed.last_error.slice(0, 120) : "Task failed"; }
  else if (id === "audio" && s.state === "recording") { state = "active"; detail = "Listening to the microphone"; }
  else if (last && (done || finishedAgo < 8)) { state = "completed"; detail = done ? "All work finished" : `Task #${last.id} just finished`; }
  else if (last) detail = `Idle ${DOT} last run ${Math.max(1, Math.round(finishedAgo / 60))} min ago`;
  else if (!av.ok) { state = "disabled"; detail = `No model can run this task now: ${av.why}`; }
  if (inside && (state === "idle" || state === "completed")) detail = `Runs inside ${META[NODE_OF[inside.kind] ?? "writing"].name} task #${inside.id}; no separate task of its own`;
  let progress: number | undefined;
  if (id === "audio") { const c = s.chunks, tot = (c.done ?? 0) + (c.pending ?? 0) + (c.failed ?? 0); if (tot > 0) progress = (c.done ?? 0) / tot; }
  return { state, detail, running, queued: pending.length, last, failed, lastFailed, progress, parts: pt, summary: sumText(pt) };
}

export function useNow(active: boolean) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => { if (!active) return; const id = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(id); }, [active]);
  return active ? now : Date.now();
}

/** "12 s ago", "4 min ago", "3 h ago". */
function rel(now: number, ts: number | null): string {
  if (!ts) return "";
  const s = Math.max(0, Math.round(now / 1000 - ts));
  return s < 90 ? `${s} s ago` : s < 5400 ? `${Math.round(s / 60)} min ago` : `${Math.round(s / 3600)} h ago`;
}
const clock = (ts: number | null) => (ts ? new Date(ts * 1000).toLocaleTimeString("en-GB") : "");

/** One drawn glyph per agent. Shapes differ on purpose so an agent is recognisable without its label. */
function Glyph({ id }: { id: Id }) {
  switch (id) {
    case "orchestrator": return <><circle className="core" r="3.2" /><circle className="orbit" r="8" strokeDasharray="1.6 3.1" /></>;
    case "audio": return <>{[[-6, 2], [-3, 5], [0, 8], [3, 5], [6, 2]].map(([x, h], i) => <line key={x} className="bar" style={{ animationDelay: `${i * 0.11}s` }} x1={x} x2={x} y1={-h} y2={h} />)}</>;
    case "vision": return <><path d="M-9 0C-5 -6 5 -6 9 0C5 6 -5 6 -9 0Z" /><circle className="iris" r="2.6" /></>;
    case "document": return <g className="pg"><path d="M-5.5 -8H2.5L6 -4.5V8H-5.5Z" /><path d="M2.5 -8V-4.5H6" /><path d="M-2.5 0H3M-2.5 3.5H3" /></g>;
    case "context": return <g className="venn"><circle cx="-3.6" cy="2.2" r="4.6" /><circle cx="3.6" cy="2.2" r="4.6" /><circle cx="0" cy="-4" r="4.6" /></g>;
    case "writing": return <><g className="pen"><path d="M-7 7L-6 3L3.5 -6.5L6.5 -3.5L-3 6Z" /><path d="M1 -4L4 -1" /></g><path className="line" d="M-1 8.5H8" /></>;
    case "applier": return <g className="stamp"><rect x="-7" y="-7" width="14" height="14" rx="3" /><path d="M-3.4 .2L-.8 2.8L3.8 -2.6" /></g>;
    case "quality": return <g className="lens"><circle cx="-1.5" cy="-1.5" r="5.5" /><path d="M2.6 2.6L7.5 7.5" /></g>;
    case "correction": return <><circle r="6" /><path className="cross" d="M0 -9V-3M0 3V9M-9 0H-3M3 0H9" /></>;
    case "assistant": return <g className="bub"><path d="M-8 -6.5H8V4H1.5L-3 8V4H-8Z" /><path d="M-3.6 -1.2H3.6" /></g>;
  }
}

/** Segmented ring: `pathLength=100` makes every dash a share of the circle, whatever the radius. */
function Segs({ p }: { p: Part[] }) {
  const total = p.reduce((s, x) => s + x.weight, 0);
  const gap = p.length > 1 ? 1.8 : 0;
  let at = 0;
  return (
    <g className="segs" transform="rotate(-90)">{p.map((x, i) => {
      const share = (x.weight / total) * 100, len = Math.max(0.8, share - gap), off = -at;
      at += share;
      return <circle key={i} className={`seg ${x.state}`} r="28" pathLength={100} strokeDasharray={`${len} ${100 - len}`} strokeDashoffset={off} />;
    })}</g>
  );
}

/** Orb body shared by the hub and the compact strip: segments (tasks) or ring (state), disc, glyph (identity), cue (shape that repeats the state without colour). */
function OrbBody({ id, state, queued, hit, segs }: { id: Id; state: AgentState; queued: number; hit?: boolean; segs: Part[] | null }) {
  return (
    <g className={`orb-body ${hit ? "hit" : ""} ${META[id].embedded ? "" : "seg"}`} data-agent={id} data-state={state}>
      <circle className="pulse" r="22" />
      <circle className="disc" r="22" />
      <circle className="gloss" r="22" />
      {META[id].embedded ? <circle className="ring" r="25.5" /> : segs && segs.length ? <Segs p={segs} /> : <circle className="track" r="28" />}
      <g className="glyph"><Glyph id={id} /></g>
      {state === "failed" && <g className="cue err" transform="translate(17 -17)"><circle r="7.5" /><path d="M0 -3.6V.8M0 3.6V3.7" /></g>}
      {state === "completed" && <g className="cue ok" transform="translate(17 -17)"><circle r="7.5" /><path d="M-3.2 .2L-.8 2.7L3.4 -2.4" /></g>}
      {state === "disabled" && <g className="cue off" transform="translate(17 -17)"><circle r="7.5" /><path d="M-3.4 3.4L3.4 -3.4" /></g>}
      {queued > 0 && state !== "processing" && state !== "failed" && state !== "completed" && <g className="cue qb" transform="translate(17 -17)"><circle r="7.5" /><text textAnchor="middle" y="3.6">{queued > 9 ? "9+" : queued}</text></g>}
    </g>
  );
}

const orbStyle = (id: Id) => ({ "--h": META[id].hue, "--s": `${META[id].sat}%` }) as React.CSSProperties;
const spoke = (id: Id, back = false) => { const a = POS[id], b = POS.orchestrator; const [p, q] = back ? [b, a] : [a, b]; return `M${p.x} ${p.y} L${q.x} ${q.y}`; };

/** Real pipeline of the lesson. Node states and rings come from the saved task queue and the recorder; hand-offs come from the backend, which derives them from real task relations. Nothing is scripted. */
export function AgentCenter({ sid, status, compact }: { sid: string; status: SessionStatus; compact?: boolean }) {
  const toast = useToast();
  const trace = usePoll(() => api.trace(sid), 2000, [sid]);
  const routing = usePoll(api.routing, 15000, []);
  const health = usePoll(api.health, 30000, []);
  const tasks = trace.data?.tasks ?? [];
  const hands: Handoff[] = [...(trace.data?.handoffs ?? [])].sort((a, b) => (b.at ?? 0) - (a.at ?? 0));
  const busy = tasks.some((t) => t.state === "running") || status.state === "recording";
  const now = useNow(busy);

  const avail = (id: Id): Avail => {
    const cfg = META[id].cfg, ac = cfg ? routing.data?.agents_chains?.[cfg] : undefined;
    if (!routing.data || !cfg || !ac) return { ok: true, off: false, why: "", models: [] };
    const live = ac.chain.filter((r) => r.provider !== "mock" || health.data?.allow_mock);
    const models = live.map((r) => ({ display: r.display, reason: r.reason }));
    if (!ac.enabled) return { ok: false, off: true, why: "Turned off in Settings", models };
    if (cfg === "document") return { ok: true, off: false, why: "", models };
    return { ok: live.some((r) => r.reason === null), off: false, why: live.find((r) => r.reason)?.reason ?? "no model is configured", models };
  };
  const av = Object.fromEntries(ORDER.map((id) => [id, avail(id)])) as Record<Id, Avail>;
  const comp = Object.fromEntries(ORDER.map((id) => [id, compute(id, tasks, status, av[id], now)])) as Record<Id, Computed>;
  const first = WORKERS.find((id) => ["processing", "failed", "waiting", "active"].includes(comp[id].state)) ?? "writing";
  const [sel, setSel] = useState<Id | null>(null);
  const [open, setOpenRaw] = useState(() => {
    try { const v = sessionStorage.getItem("ua.agentCenter.open"); if (v === "1" || v === "0") return v === "1"; } catch { /* storage unavailable: use the default */ }
    return window.innerHeight >= 1000;                                   // short windows start with the compact strip so the assistant keeps its room
  });
  const setOpen = (v: boolean) => { setOpenRaw(v); try { sessionStorage.setItem("ua.agentCenter.open", v ? "1" : "0"); } catch { /* ignore */ } };   // the choice survives leaving and re-entering the lesson screen
  const cur = sel ?? first;
  const c = comp[cur], m = META[cur];
  const queued = Object.values(status.agents).reduce((n, a) => n + a.queued + a.running, 0);
  const myTasks = (cur === "orchestrator" ? tasks : tasks.filter((t) => m.kinds.includes(t.kind))).slice(0, 4);
  const latest = hands[0];
  const mine = hands.filter((h) => cur === "orchestrator" || NODE_OF[h.from_kind] === cur || NODE_OF[h.to_kind] === cur).slice(0, 3);
  // A spoke is highlighted (not animated) while a real hand-off over it has a child task running right now.
  const liveNodes = new Set(hands.filter((h) => h.to_state === "running").flatMap((h) => [NODE_OF[h.from_kind], NODE_OF[h.to_kind]]));

  // A packet travels once, when a hand-off appears that this view had not seen: source -> Orchestrator -> destination, the way the task really moves.
  const seen = useRef<Set<string> | null>(null);
  const [packets, setPackets] = useState<{ key: string; d: string; delay: number }[]>([]);
  const [flight, setFlight] = useState<Handoff[]>([]);
  const [hit, setHit] = useState<Id[]>([]);
  useEffect(() => { seen.current = null; setPackets([]); setFlight([]); setHit([]); }, [sid]);
  useEffect(() => {
    const hs = trace.data?.handoffs;
    if (!hs) return;
    if (seen.current === null) { seen.current = new Set(hs.map((h) => h.id)); return; }
    const fresh = hs.filter((h) => !seen.current!.has(h.id) && NODE_OF[h.from_kind] && NODE_OF[h.to_kind]);
    hs.forEach((h) => seen.current!.add(h.id));
    if (!fresh.length) return;
    const add = fresh.slice(-4).flatMap((h, i) => {
      const a = NODE_OF[h.from_kind], b = NODE_OF[h.to_kind];     // a hand-off to or from the Orchestrator itself has only one leg
      return [...(a !== "orchestrator" ? [{ key: `${h.id}-a`, d: spoke(a), delay: i * 0.5 }] : []), ...(b !== "orchestrator" ? [{ key: `${h.id}-b`, d: spoke(b, true), delay: i * 0.5 + (a !== "orchestrator" ? 0.9 : 0) }] : [])];
    });
    setPackets((p) => [...p.slice(-8), ...add]);
    setTimeout(() => setPackets((p) => p.filter((x) => !add.includes(x))), 4200);
    const card = fresh.slice(-3);
    setFlight(card);
    setTimeout(() => setFlight((f) => f.filter((x) => !card.includes(x))), 6000);
    const ids = [...new Set(["orchestrator" as Id, ...fresh.flatMap((h) => [NODE_OF[h.from_kind], NODE_OF[h.to_kind]])])];
    setHit((p) => [...new Set([...p, ...ids])]);
    setTimeout(() => setHit((p) => p.filter((x) => !ids.includes(x))), 2600);
  }, [trace.data]);

  const pick = (id: Id) => setSel(id);
  const onNodeKey = (e: React.KeyboardEvent, id: Id) => {
    const step = e.key === "ArrowRight" || e.key === "ArrowDown" ? 1 : e.key === "ArrowLeft" || e.key === "ArrowUp" ? -1 : 0;
    if (!step && e.key !== "Home" && e.key !== "End") return;
    e.preventDefault();
    const next = e.key === "Home" ? ORDER[0] : e.key === "End" ? ORDER[ORDER.length - 1] : ORDER[(ORDER.indexOf(id) + step + ORDER.length) % ORDER.length];
    pick(next);
    requestAnimationFrame(() => document.querySelector<HTMLElement>(`[data-orb="${next}"], [data-strip-orb="${next}"]`)?.focus());
  };
  const hl = (h: Handoff) => `${NODE_OF[h.from_kind] === NODE_OF[h.to_kind] ? `${META[NODE_OF[h.from_kind] ?? "orchestrator"].name} internal step` : `${META[NODE_OF[h.from_kind] ?? "orchestrator"].name} to ${META[NODE_OF[h.to_kind] ?? "orchestrator"].name}`}: ${h.payload}, task ${h.from_task} to ${h.to_task}, ${h.status_label}`;
  const aria = (id: Id) => `${META[id].name}: ${LABEL[comp[id].state]}${comp[id].queued > 0 ? `, ${comp[id].queued} queued` : ""}${comp[id].summary ? `. Tasks: ${comp[id].summary}` : ""}${comp[id].progress !== undefined ? `. ${Math.round(comp[id].progress! * 100)}% of the audio blocks transcribed` : ""}`;
  // The nodes behave as one radio group (one tab stop; the arrow keys select and move focus together), so they are announced that way.
  const nodeBtn = (id: Id, strip: boolean) => (
    <button key={id} role="radio" data-orb={strip ? undefined : id} data-strip-orb={strip ? id : undefined} className={`ac-orb-btn ${strip ? "" : "hub-node"} ${id === "orchestrator" ? "is-hub" : ""} ${comp[id].state} ${cur === id ? "sel" : ""} ${!strip && liveNodes.has(id) ? "linked" : ""}`}
      style={strip ? orbStyle(id) : { ...orbStyle(id), left: `${POS[id].x}%`, top: `${POS[id].y}%` }} onClick={() => pick(id)} onKeyDown={(e) => onNodeKey(e, id)}
      tabIndex={cur === id ? 0 : -1} title={aria(id)} aria-label={aria(id)} aria-checked={cur === id}>
      <svg viewBox="-31 -31 62 62" aria-hidden="true"><OrbBody id={id} state={comp[id].state} queued={comp[id].queued} hit={hit.includes(id)} segs={comp[id].parts} /></svg>
      {!strip && <span className="hub-label" aria-hidden="true">{META[id].name}</span>}
      {!strip && comp[id].progress !== undefined && <span className="hub-progress" aria-hidden="true"><i style={{ width: `${Math.max(4, comp[id].progress! * 100)}%` }} /></span>}
    </button>
  );
  const av_c = av[cur];

  return (
    <div className="ac">
      <div className="ac-head"><Network size={15} /><span>Agent Activity Center</span><span className="spacer" /><span className="xs faint">{queued} {queued === 1 ? "task" : "tasks"} in queue</span>
        <Button variant="ghost" size="icon sm" aria-expanded={open} aria-label={open ? "Collapse the pipeline" : "Expand the pipeline"} title={open ? "Collapse" : "Expand"} onClick={() => setOpen(!open)}>{open ? <ChevronUp size={15} /> : <ChevronDown size={15} />}</Button></div>
      <div className="sr-only" role="status">{flight.length ? flight.map(hl).join(". ") : ""}</div>
      <svg width="0" height="0" className="sr-only" aria-hidden="true" focusable="false"><defs><radialGradient id="ac-gloss" cx=".34" cy=".26" r=".85"><stop offset="0" stopColor="#fff" stopOpacity=".16" /><stop offset=".55" stopColor="#fff" stopOpacity="0" /></radialGradient></defs></svg>
      {!open && (
        <div className="ac-strip" role="radiogroup" aria-label="Agents">{ORDER.map((id) => nodeBtn(id, true))}</div>
      )}
      {open && (
        <div className="ac-hub" role="radiogroup" aria-label="Agent pipeline: the Orchestrator in the centre, the other agents around it">
          <div className="ac-stage">
            <div className="ac-floor" aria-hidden="true" />
            <svg className="ac-spokes" viewBox="0 0 100 100" aria-hidden="true">
              {SATELLITES.map((id) => <path key={id} d={spoke(id)} className={`spoke ${liveNodes.has(id) ? "live" : ""}`} />)}
              {packets.map((p) => <circle key={p.key} className="ac-packet" r="1.7" style={{ offsetPath: `path("${p.d}")`, animationDelay: `${p.delay}s` }} />)}
            </svg>
            {ORDER.map((id) => nodeBtn(id, false))}
          </div>

        </div>
      )}
      <div className={`ac-last xs ${flight.length ? "fresh" : ""}`}>
        {latest && NODE_OF[latest.from_kind] && NODE_OF[latest.to_kind]
          ? <><span className="faint">Last hand-off</span><span>{NODE_OF[latest.from_kind] === NODE_OF[latest.to_kind] ? `${META[NODE_OF[latest.from_kind]].name} ${DOT} internal step` : <>{META[NODE_OF[latest.from_kind]].name} {ARROW} {META[NODE_OF[latest.to_kind]].name}</>}</span><Badge tone={latest.to_state === "failed" ? "err" : latest.to_state === "running" ? "info" : latest.to_state === "done" ? "ok" : "warn"}>{latest.status_label}</Badge>
            <span className="faint ac-meta">{latest.payload}{latest.detail ? ` (${latest.detail})` : ""} {DOT} task #{latest.from_task} {ARROW} #{latest.to_task} {DOT} {clock(latest.at)} {DOT} {rel(now, latest.at)}</span></>
          : <span className="faint">No hand-off yet in this lesson. Agents stay idle until the queue creates work.</span>}
      </div>
      <div className="ac-detail" style={orbStyle(cur)}>
        <div className="row"><b style={{ fontWeight: 500 }}>{m.name}{m.embedded || cur === "orchestrator" ? "" : " Agent"}</b><Badge tone={TONE[c.state]}>{c.state === "processing" ? <><span className="dot work" />Processing</> : c.state === "failed" ? <><AlertTriangle size={12} />Failed</> : c.state === "completed" ? <><CheckCircle2 size={12} />Completed</> : c.state === "waiting" ? <><Hourglass size={12} />Waiting</> : LABEL[c.state]}</Badge></div>
        <div className="xs faint" style={{ marginTop: 4 }}>{m.what}</div>
        <div className="small" style={{ marginTop: 6 }}>{c.detail}</div>
        {av_c.models.length > 0 && <div className="xs faint" style={{ marginTop: 4 }}>Model: <span style={{ color: "var(--text)" }}>{av_c.models[0].display}</span>{av_c.models[1] ? <> {DOT} backup {av_c.models[1].display}</> : ""}{av_c.models[0].reason ? <> {DOT} <span style={{ color: "var(--warn)" }}>{av_c.models[0].reason}</span></> : ""}</div>}
        {c.parts && <div className="xs faint" style={{ marginTop: 4 }}>{cur === "orchestrator" ? "Ring: all tasks of this lesson by state." : "Ring: one segment per task, oldest first."} {c.summary ? `Now: ${c.summary}.` : "No task yet."}</div>}
        {c.lastFailed && (
          <div className="row wrap" style={{ marginTop: 8, gap: 8 }}>
            {c.state !== "failed" && <span className="xs" style={{ color: "var(--warn)" }}>Task #{c.lastFailed.id} failed earlier and stays failed until it is retried{c.lastFailed.last_error ? `: ${c.lastFailed.last_error.slice(0, 90)}` : "."}</span>}
            <Button size="sm" onClick={async () => { try { await api.retryTask(c.lastFailed!.id); toast("ok", "Task queued again"); trace.reload(); } catch (e) { toast("err", e instanceof Error ? e.message : "Could not retry"); } }}><RefreshCw size={13} />Retry task #{c.lastFailed.id}</Button>
          </div>
        )}
        {!compact && mine.length > 0 && (
          <div className="ac-tasks">{mine.map((h) => (
            <div key={h.id} className="xs row" style={{ gap: 8, alignItems: "flex-start" }}><span className="tnum faint" style={{ flex: "none" }}>#{h.from_task}{ARROW}#{h.to_task}</span><span style={{ flex: 1, minWidth: 0 }}>{META[NODE_OF[h.from_kind] ?? "orchestrator"].name} {ARROW} {META[NODE_OF[h.to_kind] ?? "orchestrator"].name} {DOT} {h.payload} {DOT} {h.status_label}</span><span className="faint tnum" style={{ flex: "none" }}>{clock(h.at)}</span></div>
          ))}</div>
        )}
        {!compact && myTasks.length > 0 && (
          <div className="ac-tasks">{myTasks.map((t) => (
            <div key={t.id} className="xs row" style={{ gap: 8 }}><span className="tnum faint">#{t.id}</span><span className="truncate" style={{ flex: 1 }}>{t.status_label}{t.model ? ` ${DOT} ${t.model}` : ""}{t.attempts > 1 ? ` ${DOT} attempt ${t.attempts}` : ""}</span><span className="faint tnum">{t.state === "running" ? `since ${rel(now, t.started_at)}` : t.finished_at ? rel(now, t.finished_at) : ""}</span></div>
          ))}</div>
        )}
      </div>
    </div>
  );
}
