import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, ChevronDown, CircleSlash, Clock, Copy, Hourglass, LoaderCircle, Pause, Play, RefreshCw, ScrollText, Search, X, XCircle, CheckCircle2 } from "lucide-react";
import { api } from "../api";
import type { LogCall, LogEntry, LogFeed, LogModel, LogRange, LogStatus, LogTask } from "../types";
import { Badge, Button, Empty, Segmented, Skeleton, relTime, useToast } from "../ui";

type View = "timeline" | "models";

const KIND_LABEL: Record<string, string> = {
  stt: "Transcription", notes: "Notes update", vision: "Photo reading", document: "Document reading", quality: "Quality review",
  correction: "Correction", finalize: "Closing the lesson", complete: "Final export", chat: "Chat answer",
};
const CLASS_LABEL: Record<string, string> = {
  rate_limited: "Rate limited", quota_exhausted: "Daily quota reached", provider_unavailable: "Provider unavailable", timeout: "Timed out",
  invalid_output: "Invalid output", network_blocked: "Network blocked", auth_failed: "Key rejected", model_not_found: "Model not found",
};
const classLabel = (c: string | null) => c ? CLASS_LABEL[c] ?? c.replace(/_/g, " ").replace(/^./, (m) => m.toUpperCase()) : null;

const n0 = (n: number) => n.toLocaleString("en-GB");
const fmtTok = (n: number | null | undefined) => n == null ? "–" : n >= 10000 ? `${(n / 1000).toFixed(0)}k` : n >= 1000 ? `${(n / 1000).toFixed(1)}k` : String(n);
const fmtSec = (s: number | null | undefined) => s == null ? "–" : s < 10 ? `${s.toFixed(1)} s` : s < 60 ? `${Math.round(s)} s` : `${Math.floor(s / 60)} min ${Math.round(s % 60)} s`;
const clock = (ts: number) => new Date(ts * 1000).toLocaleTimeString("en-GB", { hour12: false });
const longTime = (ts: number | null) => ts ? new Date(ts * 1000).toLocaleString("en-GB", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false }) : "–";
const waitText = (s: number) => s < 90 ? `${Math.max(1, Math.round(s))} s` : s < 5400 ? `${Math.round(s / 60)} min` : `${(s / 3600).toFixed(1)} h`;
function dayLabel(ts: number): string {
  const d = new Date(ts * 1000), t = new Date();
  const same = (a: Date, b: Date) => a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate();
  if (same(d, t)) return "Today";
  const y = new Date(t); y.setDate(t.getDate() - 1);
  return same(d, y) ? "Yesterday" : d.toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" });
}
const rangeStart: Record<LogRange, string> = { "1h": "1 hour ago", "24h": "24 hours ago", "7d": "7 days ago", all: "First call" };

/** Polls /logs. A response that belongs to older filters is dropped, so a slow answer can never overwrite a newer one. */
function useLogFeed(params: Parameters<typeof api.logs>[0], live: boolean) {
  const [data, setData] = useState<LogFeed | null>(null);
  const [error, setError] = useState<string | null>(null);
  const seq = useRef(0);
  const key = JSON.stringify(params);
  const load = useCallback(async () => {
    const mine = ++seq.current;
    try {
      const d = await api.logs(JSON.parse(key));
      if (mine === seq.current) { setData(d); setError(null); }
    } catch (e) {
      if (mine === seq.current) setError(e instanceof Error ? e.message : "Unknown error");
    }
  }, [key]);
  useEffect(() => {
    load();
    if (!live) return;
    const id = setInterval(() => { if (!document.hidden) load(); }, 2000);
    return () => clearInterval(id);
  }, [load, live]);
  return { data, error, reload: load, key };
}

export function LogScreen() {
  const toast = useToast();
  const [text, setText] = useState("");
  const [q, setQ] = useState("");
  const [status, setStatus] = useState<LogStatus>("all");
  const [range, setRange] = useState<LogRange>("24h");
  const [model, setModel] = useState("");
  const [view, setView] = useState<View>("timeline");
  const [live, setLive] = useState(true);
  const [limit, setLimit] = useState(150);
  const [openId, setOpenId] = useState<string | null>(null);
  const search = useRef<HTMLInputElement>(null);

  useEffect(() => { const id = setTimeout(() => setQ(text.trim()), 220); return () => clearTimeout(id); }, [text]);
  useEffect(() => { setLimit(150); }, [q, status, range, model]);
  useEffect(() => {      // "/" jumps to the search box, like in most log viewers
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      if (e.key === "/" && !e.ctrlKey && !e.metaKey && t && !/^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName) && !t.isContentEditable) { e.preventDefault(); search.current?.focus(); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const { data, error, reload, key } = useLogFeed({ q, status, range, model, limit, per_model: view === "models" ? 5 : undefined }, live);

  // Rows that appeared (or changed state) since the previous answer get a brief highlight. A new set of filters starts a new baseline.
  const seen = useRef<Set<string>>(new Set());
  const baseline = useRef(true);
  const [fresh, setFresh] = useState<Set<string>>(new Set());
  useEffect(() => { baseline.current = true; seen.current = new Set(); setFresh(new Set()); }, [q, status, range, model]);
  useEffect(() => {
    if (!data) return;
    const sigs = data.entries.map((e) => `${e.id}|${e.status}`);
    if (baseline.current) { baseline.current = false; sigs.forEach((s) => seen.current.add(s)); return; }
    const added = sigs.filter((s) => !seen.current.has(s));
    sigs.forEach((s) => seen.current.add(s));
    if (!added.length) return;
    setFresh(new Set(added));
    const id = setTimeout(() => setFresh(new Set()), 2600);
    return () => clearTimeout(id);
  }, [data]);

  const filtered = q !== "" || model !== "" || status !== "all";
  const clearFilters = () => { setText(""); setQ(""); setStatus("all"); setModel(""); };
  const totalCalls = useMemo(() => (data?.models ?? []).reduce((a, m) => a + m.calls, 0), [data]);
  const totalOk = useMemo(() => (data?.models ?? []).reduce((a, m) => a + m.ok, 0), [data]);
  const picked = data?.models.find((m) => m.key === model);
  const liveState = error && !data ? "offline" : error ? "offline" : live ? "live" : "paused";

  return (
    <div className="page lg-page">
      <div className="page-inner">
        <div className="page-head">
          <div><h1 className="page-title">Log</h1><p className="page-sub">Every call to a model, and every task still waiting to run. It updates while you watch.</p></div>
          <div className="row">
            <span className={`lg-live ${liveState}`} role="status"><span className="lg-live-dot" aria-hidden />{liveState === "live" ? "Live" : liveState === "paused" ? "Paused" : "Not connected"}</span>
            <Button size="sm" onClick={() => setLive((v) => !v)} aria-pressed={!live}>{live ? <><Pause size={14} />Pause</> : <><Play size={14} />Resume</>}</Button>
            <Button size="sm" onClick={reload}><RefreshCw size={14} />Refresh</Button>
          </div>
        </div>

        {error && <div className="callout err" role="alert" style={{ marginBottom: "var(--s-5)" }}><span><AlertTriangle size={14} style={{ verticalAlign: -2, marginRight: 6 }} />Could not read the log: {error}. {live ? "It will try again in a moment." : "Resume to try again."}</span></div>}

        <Pulse data={data} status={status} range={range} totalCalls={totalCalls} totalOk={totalOk} onStatus={setStatus} />

        <div className="lg-toolbar">
          <div className="lg-search">
            <Search size={15} aria-hidden />
            <input ref={search} className="input" type="search" value={text} placeholder="Search model, agent, error, status code or lesson" aria-label="Search the log"
              onChange={(e) => setText(e.target.value)} onKeyDown={(e) => { if (e.key === "Escape") { setText(""); (e.target as HTMLInputElement).blur(); } }} />
            {text ? <button type="button" className="lg-clear" aria-label="Clear the search" onClick={() => { setText(""); search.current?.focus(); }}><X size={14} /></button> : <kbd aria-hidden>/</kbd>}
          </div>
          <Segmented<LogStatus> label="Show" value={status} onChange={setStatus} options={[
            { id: "all", label: <>All{data && <em className="lg-n">{n0(data.counts.all)}</em>}</> },
            { id: "ok", label: <>Succeeded{data && <em className="lg-n">{n0(data.counts.ok)}</em>}</> },
            { id: "failed", label: <>Failed{data && <em className="lg-n">{n0(data.counts.failed)}</em>}</> },
            { id: "todo", label: <>To do{data && <em className="lg-n">{n0(data.counts.todo)}</em>}</> },
          ]} />
          <Segmented<LogRange> label="Time range" value={range} onChange={setRange} options={[{ id: "1h", label: "1 h" }, { id: "24h", label: "24 h" }, { id: "7d", label: "7 days" }, { id: "all", label: "All time" }]} />
          <Segmented<View> label="Layout" value={view} onChange={setView} options={[{ id: "timeline", label: "Timeline" }, { id: "models", label: "By model" }]} />
        </div>

        {model && <div className="lg-chips"><span className="lg-chip">Model: <strong>{picked?.label ?? model.split(":").slice(1).join(":")}</strong><button type="button" aria-label="Show all models" onClick={() => setModel("")}><X size={12} /></button></span></div>}

        <div className="lg-layout">
          <Rail models={data?.models ?? null} total={totalCalls} value={model} onPick={(k) => { setModel(k); }} />
          <div className="lg-main">
            {!data && !error ? <div className="card flush" style={{ padding: 20 }}><div className="stack" style={{ gap: 14 }}>{[0, 1, 2, 3, 4].map((i) => <Skeleton key={i} h={40} />)}</div></div>
              : !data ? null
                : data.entries.length === 0 ? (
                  <div className="card">
                    {filtered
                      ? <Empty icon={<Search size={22} />} title="Nothing matches">{q ? <>No entry contains “{q}” with the filters you picked.</> : "No entry has this state or model in the chosen time range."}<div style={{ marginTop: 12 }}><Button size="sm" onClick={clearFilters}>Clear filters</Button></div></Empty>
                      : <Empty icon={<ScrollText size={22} />} title={range === "all" ? "Nothing has been logged yet" : "No calls in this time range"}>
                        {range === "all" ? "As soon as the app calls a model (to transcribe audio, write notes or read a photo) each call appears here, with its result." : "Calls older than this are still saved."}
                        {range !== "all" && <div style={{ marginTop: 12 }}><Button size="sm" onClick={() => setRange("all")}>Show all time</Button></div>}
                      </Empty>}
                  </div>
                ) : view === "timeline"
                  ? <Timeline data={data} fresh={fresh} openId={openId} onOpen={setOpenId} onCopy={(t) => copy(t, toast)} />
                  : <ByModel data={data} fresh={fresh} openId={openId} onOpen={setOpenId} onCopy={(t) => copy(t, toast)} onPick={(k) => { setModel(k); setView("timeline"); }} />}
            {data && view === "timeline" && data.has_more && <div className="lg-more"><span className="small faint">Showing {n0(data.entries.length)} of {n0(data.total)}</span>{limit < 1000 && <Button size="sm" onClick={() => setLimit((l) => Math.min(1000, l + 150))}>Show more</Button>}{limit >= 1000 && <span className="small faint">Narrow the search or the time range to see the rest.</span>}</div>}
          </div>
        </div>
        <span hidden>{key}</span>
      </div>
    </div>
  );
}

function copy(text: string, toast: ReturnType<typeof useToast>) {
  const done = () => toast("ok", "Details copied");
  if (window.ua?.copyText) { Promise.resolve(window.ua.copyText(text)).then(done, () => toast("err", "Could not copy")); return; }
  navigator.clipboard?.writeText(text).then(done, () => toast("err", "Could not copy"));
}

// ------------------------------------------------------------------ the pulse: four numbers and the calls over time
function Pulse({ data, status, range, totalCalls, totalOk, onStatus }: { data: LogFeed | null; status: LogStatus; range: LogRange; totalCalls: number; totalOk: number; onStatus: (s: LogStatus) => void }) {
  const buckets = data?.pulse.buckets ?? [];
  const max = Math.max(1, ...buckets.map((b) => b.ok + b.failed));
  const rate = totalCalls ? Math.round((totalOk / totalCalls) * 100) : null;
  const q = data?.queue;
  const tiles: { id: LogStatus; label: string; value: string; hint: string; tone?: "err" | "warn" }[] = [
    { id: "all", label: "Calls", value: data ? n0(totalCalls) : "–", hint: data ? `${n0(data.models.length)} ${data.models.length === 1 ? "model" : "models"} used` : "" },
    { id: "ok", label: "Succeeded", value: rate == null ? "–" : `${rate}%`, hint: data ? `${n0(totalOk)} of ${n0(totalCalls)} calls` : "" },
    { id: "failed", label: "Failed", value: data ? n0(data.counts.failed) : "–", hint: data ? (data.counts.failed ? "calls and tasks that did not finish" : "nothing failed") : "", tone: data && data.counts.failed ? "err" : undefined },
    { id: "todo", label: "To do", value: data ? n0(data.counts.todo) : "–", hint: q ? (q.running || q.waiting ? `${q.running} running · ${q.waiting} waiting for a provider` : data!.counts.todo ? "queued" : "queue is clear") : "" },
  ];
  return (
    <section className="card lg-pulse" aria-label="Summary">
      <div className="lg-tiles">
        {tiles.map((t) => (
          <button key={t.id} type="button" className={`lg-tile ${t.tone ?? ""}`} aria-pressed={status === t.id} onClick={() => onStatus(status === t.id ? "all" : t.id)}>
            <span className="lg-tile-l">{t.label}</span><span className="lg-tile-v tnum">{t.value}</span><span className="lg-tile-h">{t.hint}</span>
          </button>
        ))}
      </div>
      <div className="lg-chart" role="img" aria-label={data ? `Calls over time: ${totalOk} succeeded, ${totalCalls - totalOk} failed` : "Calls over time"}>
        {(buckets.length ? buckets : Array.from({ length: 48 }, (_, i) => ({ t: i, ok: 0, failed: 0 }))).map((b, i, all) => {
          const tot = b.ok + b.failed;
          const label = data ? `${clock(b.t)}: ${b.ok} succeeded${b.failed ? `, ${b.failed} failed` : ""}` : "";
          return (
            <div key={i} className={`lg-col ${tot === 0 ? "none" : ""} ${i === all.length - 1 ? "last" : ""}`} title={label}>
              {b.failed > 0 && <span className="lg-seg bad" style={{ height: `${Math.max(6, (b.failed / max) * 100)}%` }} />}
              {b.ok > 0 && <span className="lg-seg good" style={{ height: `${Math.max(6, (b.ok / max) * 100)}%` }} />}
            </div>
          );
        })}
      </div>
      <div className="lg-axis"><span>{rangeStart[range]}</span><span><i className="lg-key good" />Succeeded<i className="lg-key bad" />Failed</span><span>Now</span></div>
    </section>
  );
}

// ------------------------------------------------------------------ models rail
function Rail({ models, total, value, onPick }: { models: LogModel[] | null; total: number; value: string; onPick: (k: string) => void }) {
  return (
    <aside className="lg-rail" aria-label="Models">
      <div className="lg-rail-h">Models</div>
      <button type="button" className="lg-model all" aria-pressed={value === ""} onClick={() => onPick("")}>
        <span className="lg-model-top"><span className="lg-model-name">All models</span><span className="lg-model-n tnum">{models ? n0(total) : ""}</span></span>
      </button>
      {!models ? <div className="stack" style={{ gap: 8, padding: 4 }}><Skeleton h={58} /><Skeleton h={58} /></div> : models.map((m) => {
        const pct = m.calls ? Math.round((m.ok / m.calls) * 100) : 0;
        return (
          <button type="button" key={m.key} className="lg-model" aria-pressed={value === m.key} onClick={() => onPick(value === m.key ? "" : m.key)} title={m.last_error ? `Last error: ${m.last_error}` : undefined}>
            <span className="lg-model-top"><span className="lg-model-name truncate">{m.label}</span><span className="lg-model-n tnum">{n0(m.calls)}</span></span>
            <span className="lg-model-sub truncate">{m.provider_label}{m.is_mock ? " · test" : ""}</span>
            <span className="lg-ratio" aria-hidden><i className="good" style={{ flexGrow: m.ok }} /><i className="bad" style={{ flexGrow: m.failed }} /></span>
            <span className="lg-model-meta tnum"><span>{pct}% ok</span>{m.failed ? <b>{m.failed} failed</b> : null}<span>{fmtSec(m.avg_s)} avg</span>{m.tokens > 0 && <span>{fmtTok(m.tokens)} tokens</span>}</span>
          </button>
        );
      })}
      {models && models.length === 0 && <div className="small faint" style={{ padding: "8px 12px" }}>No model has been called in this range.</div>}
    </aside>
  );
}

// ------------------------------------------------------------------ stream
type RowProps = { fresh: Set<string>; openId: string | null; onOpen: (id: string | null) => void; onCopy: (text: string) => void };

function Timeline({ data, ...p }: { data: LogFeed } & RowProps) {
  let last = "";
  return (
    <div className="card flush lg-stream">
      {data.entries.map((e) => {
        const day = dayLabel(e.ts);
        const head = day !== last ? <div className="lg-day">{day}</div> : null;
        last = day;
        return <div key={e.id}>{head}<Row e={e} now={data.now} {...p} /></div>;
      })}
    </div>
  );
}

function ByModel({ data, onPick, ...p }: { data: LogFeed; onPick: (key: string) => void } & RowProps) {
  const groups = data.models.map((m) => ({ m, rows: data.entries.filter((e) => e.type === "call" && e.key === m.key) }))
    .map((g) => ({ ...g, count: data.status === "ok" ? g.m.ok : data.status === "failed" ? g.m.failed : g.m.calls }));
  const unassigned = data.entries.filter((e) => e.type === "task" && !e.model);
  return (
    <div className="stack" style={{ gap: "var(--s-4)" }}>
      {groups.filter((g) => g.count > 0).map(({ m, rows, count }) => (
        <section className="card flush lg-stream" key={m.key}>
          <header className="lg-group-h">
            <div className="grow" style={{ minWidth: 0 }}><div className="lg-group-t truncate">{m.label}</div><div className="xs faint">{m.provider_label}</div></div>
            <span className="lg-group-s tnum"><b>{n0(m.calls)}</b> calls · <b className={m.failed ? "bad" : ""}>{n0(m.failed)}</b> failed · {fmtSec(m.avg_s)} avg · {fmtTok(m.tokens)} tokens</span>
            <Button size="sm" variant="ghost" onClick={() => onPick(m.key)}>Open timeline</Button>
          </header>
          {rows.map((e) => <Row key={e.id} e={e} now={data.now} {...p} />)}
          {count > rows.length && <button type="button" className="lg-all" onClick={() => onPick(m.key)}>Show all {n0(count)} in the timeline</button>}
        </section>
      ))}
      {unassigned.length > 0 && (
        <section className="card flush lg-stream">
          <header className="lg-group-h"><div className="grow"><div className="lg-group-t">No model yet</div><div className="xs faint">The router picks the model when a task runs. Until then there is nothing to attribute.</div></div></header>
          {unassigned.map((e) => <Row key={e.id} e={e} now={data.now} {...p} />)}
        </section>
      )}
    </div>
  );
}

function Row({ e, now, fresh, openId, onOpen, onCopy }: { e: LogEntry; now: number } & RowProps) {
  const open = openId === e.id;
  const isFresh = fresh.has(`${e.id}|${e.status}`);
  const tone = e.type === "call" ? (e.status === "ok" ? "good" : "bad") : e.status === "failed" ? "bad" : e.status === "running" ? "work" : e.status === "cancelled" ? "off" : e.status === "pending" ? "idle" : "wait";
  return (
    <div className={`lg-item ${open ? "open" : ""} ${isFresh ? "fresh" : ""}`}>
      <button type="button" className={`lg-row ${tone}`} aria-expanded={open} aria-controls={`lg-d-${e.id}`} onClick={() => onOpen(open ? null : e.id)}>
        <span className="lg-stripe" aria-hidden />
        <span className="lg-ico" role="img" aria-label={e.type === "call" ? (e.status === "ok" ? "Succeeded" : "Failed") : (e as LogTask).status_label}>{icon(e)}</span>
        <time className="lg-time tnum" dateTime={new Date(e.ts * 1000).toISOString()} title={relTime(e.ts)}>{clock(e.ts)}</time>
        {e.type === "call" ? <CallMain c={e} /> : <TaskMain t={e} />}
        {e.type === "call" ? <CallSide c={e} /> : <TaskSide t={e} />}
        <ChevronDown size={15} className="lg-chev" aria-hidden />
      </button>
      {open && <Detail e={e} now={now} id={`lg-d-${e.id}`} onCopy={onCopy} />}
    </div>
  );
}

function icon(e: LogEntry) {
  if (e.type === "call") return e.status === "ok" ? <CheckCircle2 size={16} /> : <XCircle size={16} />;
  switch (e.status) {
    case "running": return <LoaderCircle size={16} className="lg-spin" />;
    case "failed": return <XCircle size={16} />;
    case "cancelled": return <CircleSlash size={16} />;
    case "pending": return <Clock size={16} />;
    default: return <Hourglass size={16} />;
  }
}

function CallMain({ c }: { c: LogCall }) {
  return (
    <span className="lg-main-col">
      <span className="lg-title"><span className="truncate">{c.model_label}</span><span className="lg-prov">{c.provider_label}</span>{c.is_mock && <Badge tone="mock">test</Badge>}</span>
      <span className="lg-sub truncate">
        {c.agent_label ?? "No agent"} · {c.stage}{c.session_title ? ` · ${c.session_title}` : ""}
        {c.status === "failed" && (c.error || c.error_class) && <span className="lg-errline"> · {classLabel(c.error_class) ?? ""}{c.error ? `${c.error_class ? ": " : ""}${c.error}` : ""}</span>}
      </span>
    </span>
  );
}
function CallSide({ c }: { c: LogCall }) {
  return (
    <span className="lg-side">
      {c.status === "failed" ? (c.http_status && c.http_status >= 400 ? <Badge tone="err">HTTP {c.http_status}</Badge> : c.error_class ? <Badge tone="err">{classLabel(c.error_class)}</Badge> : null) : null}
      <span className="lg-num tnum">{fmtSec(c.seconds)}</span>
      <span className="lg-num faint tnum">{c.in_tokens != null || c.out_tokens != null ? `${fmtTok(c.in_tokens)} → ${fmtTok(c.out_tokens)}` : "no tokens"}</span>
    </span>
  );
}
function TaskMain({ t }: { t: LogTask }) {
  return (
    <span className="lg-main-col">
      <span className="lg-title"><span className="truncate">{KIND_LABEL[t.kind] ?? t.kind}</span><span className="lg-prov">Task</span></span>
      <span className="lg-sub truncate">{t.agent_label ?? "No agent"}{t.session_title ? ` · ${t.session_title}` : ""} · {t.model_label ? t.model_label : "model chosen when it runs"}{t.error && t.status !== "pending" ? <span className="lg-errline"> · {t.error}</span> : null}</span>
    </span>
  );
}
function TaskSide({ t }: { t: LogTask }) {
  const tone = t.status === "failed" ? "err" : t.status === "running" ? "info" : t.status === "cancelled" || t.status === "pending" ? "" : "warn";
  return (
    <span className="lg-side">
      <Badge tone={tone}>{t.status_label}</Badge>
      {t.retry_in_s != null && t.retry_in_s > 0 ? <span className="lg-num faint tnum">retry in {waitText(t.retry_in_s)}</span> : t.attempts > 0 ? <span className="lg-num faint tnum">attempt {t.attempts} of {t.max_attempts}</span> : <span className="lg-num faint">not started</span>}
    </span>
  );
}

function Detail({ e, now, id, onCopy }: { e: LogEntry; now: number; id: string; onCopy: (t: string) => void }) {
  const rows: [string, string | null][] = e.type === "call" ? [
    ["Result", e.status === "ok" ? "Succeeded" : "Failed"], ["Started", longTime(e.ts)], ["Duration", fmtSec(e.seconds)],
    ["Provider", e.provider_label], ["Model", e.model], ["Agent", e.agent_label], ["Stage", e.stage],
    ["Task", e.task_id != null ? `#${e.task_id}` : "none"], ["Attempt", e.attempt != null ? String(e.attempt) : null], ["Lesson", e.session_title ?? (e.session_id ? "Untitled lesson" : null)],
    ["Tokens in", e.in_tokens != null ? n0(e.in_tokens) : null], ["Tokens out", e.out_tokens != null ? n0(e.out_tokens) : null],
    ["HTTP status", e.http_status != null ? String(e.http_status) : null], ["Failure type", classLabel(e.error_class)], ["Skipped before", e.fallback_from],
  ] : [
    ["State", e.status_label], ["Updated", longTime(e.ts)], ["Created", longTime(e.created_at)], ["Started", longTime(e.started_at)], ["Finished", longTime(e.finished_at)],
    ["Task", `#${e.task_id} · ${KIND_LABEL[e.kind] ?? e.kind}`], ["Agent", e.agent_label], ["Lesson", e.session_title ?? (e.session_id ? "Untitled lesson" : null)],
    ["Attempts", `${e.attempts} of ${e.max_attempts}`], ["Next try", e.retry_in_s != null && e.retry_in_s > 0 ? `in ${waitText(e.retry_in_s)}` : null], ["Model", e.model_label ?? "chosen when it runs"], ["Failure code", e.error_code],
  ];
  const shown = rows.filter(([, v]) => v != null && v !== "" && v !== "–");
  const text = [`${e.type === "call" ? e.model_label : KIND_LABEL[e.kind] ?? e.kind} · ${e.type === "call" ? (e.status === "ok" ? "succeeded" : "failed") : e.status_label}`,
    ...shown.map(([k, v]) => `${k}: ${v}`), ...(e.error ? [`Error: ${e.error}`] : [])].join("\n");
  void now;
  return (
    <div className="lg-detail" id={id}>
      <dl>{shown.map(([k, v]) => <div key={k}><dt>{k}</dt><dd className={k === "Model" ? "mono" : ""}>{v}</dd></div>)}</dl>
      {e.error && <pre className="lg-err selectable">{e.error}</pre>}
      <div className="row"><Button size="sm" variant="ghost" onClick={() => onCopy(text)}><Copy size={13} />Copy details</Button></div>
    </div>
  );
}
