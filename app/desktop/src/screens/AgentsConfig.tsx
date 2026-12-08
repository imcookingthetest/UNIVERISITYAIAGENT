import { useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, ArrowDown, ArrowUp, Boxes, Lock, Pencil, Plus, RotateCcw, Save, SlidersHorizontal, Trash2, X } from "lucide-react";
import { api, ApiError } from "../api";
import type { AgentConfig, AgentDraft, AgentModelOption, AgentsConfigInfo, AgentStats, AgentsValidation, OrchKnob, OrchValues } from "../types";
import { Badge, Button, Card, Field, Modal, Switch, usePoll, useToast } from "../ui";

const PRESET_ORDER = ["best", "recommended", "cloudflare_only"] as const;
const PROVIDER_LABEL: Record<string, string> = { cloudflare: "Cloudflare Workers AI", gemini: "Google AI Studio", blazeapi: "BlazeAPI", bazaarlink: "BazaarLink", router9: "Router9" };
const f =(n: number) => n.toLocaleString("en-GB");

/** What this agent really did so far: every attempt toward a model, failed ones included. Tokens only when a provider reported them. */
function AgentStatsLine({ s }: { s: AgentStats | null }) {
  if (!s) return <div className="xs faint">No model request yet.</div>;
  const tokens = s.calls_with_tokens === 0 ? "tokens not reported" : `${f(s.in_tokens)} in · ${f(s.out_tokens)} out tokens${s.calls_without_tokens > 0 ? ` (${s.calls_with_tokens} of ${s.calls_with_tokens + s.calls_without_tokens} calls reported)` : ""}`;
  return (
    <div className="xs faint selectable">
      {f(s.attempts)} request{s.attempts === 1 ? "" : "s"} · <span style={s.failed ? { color: "var(--warn)" } : undefined}>{f(s.failed)} failed</span> · {tokens} · last run {new Date(s.last_ts * 1000).toLocaleString("en-GB")}{s.last_ok ? "" : " (failed)"} on {s.last_model}
    </div>
  );
}
/** Unsaved edits, kept while the person looks at another Settings section (the editor remounts). Cleared on save, discard or profile switch. */
let stash: { base: string; draft: Record<string, AgentDraft>; orch: OrchValues; from: string } | null = null;

const toDraft = (agents: AgentConfig[]): Record<string, AgentDraft> =>
  Object.fromEntries(agents.map((a) => [a.id, { enabled: a.enabled, chain: a.chain.map((c) => c.key), ceiling: a.ceiling, max_requests_day: a.max_requests_day }]));
/** Same text for the same values whatever the key order, so "unsaved changes" is never a false alarm. */
const stable = (o: OrchValues) => JSON.stringify(Object.fromEntries(Object.entries(o).sort(([a], [b]) => a.localeCompare(b))));
const knobProblem = (k: OrchKnob, v: number | undefined) =>
  v === undefined ? null : !Number.isFinite(v) || v < k.min || v > k.max ? `Choose a value between ${f(k.min)} and ${f(k.max)} ${k.unit}.` : k.integer && !Number.isInteger(v) ? "Use a whole number." : null;

/** The orchestrator has no AI model: these are the real settings of the plain code that creates and orders the tasks. Empty means the default. */
function OrchestratorCard({ info, orch, onChange }: { info: AgentsConfigInfo; orch: OrchValues; onChange: (o: OrchValues) => void }) {
  return (
    <Card title="Orchestrator" icon={<SlidersHorizontal size={15} />}>
      <div className="xs faint" style={{ marginBottom: 8 }}>{info.orchestrator.note} They are part of the profile and apply as soon as the profile is in use. Leave a field empty to use the default.</div>
      <div className="orch-grid">
        {info.orchestrator.knobs.map((k) => {
          const v = orch[k.id], bad = knobProblem(k, v);
          return (
            <div key={k.id} className="orch-knob">
              <label className="field"><span className="label">{k.label} ({k.unit})</span>
                <input className="input" type="number" min={k.min} max={k.max} step={k.integer ? 1 : "any"} placeholder={`${f(k.default)} (default)`} value={v ?? ""} aria-invalid={bad ? true : undefined}
                  onChange={(e) => { const next = { ...orch }; if (e.target.value === "") delete next[k.id]; else next[k.id] = Number(e.target.value); onChange(next); }} /></label>
              <div className="xs faint">{k.help}</div>
              {bad && <div className="xs" role="alert" style={{ color: "var(--err)" }}>{bad}</div>}
            </div>
          );
        })}
      </div>
    </Card>
  );
}

/** Everything a person needs to judge one model for one agent, on one line each. */
function ModelFacts({ o, agent }: { o: AgentModelOption; agent: AgentConfig }) {
  const l = o.limits;
  const lim = [l.rpm ? `${f(l.rpm)} requests/min` : null, l.tpm ? `${f(l.tpm)} tokens/min` : null, l.rpd ? `${f(l.rpd)} requests/day` : null].filter(Boolean);
  return (
    <>
      <div className="xs faint mono selectable">{o.provider} · {o.model}</div>
      <div className="xs faint">
        {o.free_tier ? (o.free_tier_basis === "account" ? (o.provider === "blazeapi" ? "Free only while BlazeAPI lists it at price 0 (checked before every request)" : "Free only on a Free account (checked before every request)") : "Free tier") : "Free tier not verified"} · {lim.length ? lim.join(" · ") : "limits not published for this model"}{l.source === "user" ? " (edited by you)" : ""}
        {o.benchmark.availability ? ` · benchmark availability ${o.benchmark.availability}` : ""}{o.benchmark.latency_s != null ? ` · about ${o.benchmark.latency_s} s per ${agent.stage === "stt" ? "audio chunk" : "call"} in the benchmark` : ""}
      </div>
      {o.notes && <div className="xs faint">Limitations: {o.notes}</div>}
    </>
  );
}

function AgentRow({ a, d, info, onChange }: { a: AgentConfig; d: AgentDraft; info: AgentsConfigInfo; onChange: (fn: (d: AgentDraft) => AgentDraft) => void }) {
  const byKey = useMemo(() => Object.fromEntries(a.models.map((m) => [m.key, m])), [a.models]);
  const live = Object.fromEntries(a.chain.map((c) => [c.key, c.reason]));
  const free = a.models.filter((m) => !d.chain.includes(m.key));
  const [said, setSaid] = useState("");
  const move = (i: number, dir: -1 | 1) => {
    if (i + dir < 0 || i + dir >= d.chain.length) return;                    // buttons at the ends stay focusable (aria-disabled) so a keyboard user keeps their place
    onChange((x) => { const c = [...x.chain]; [c[i], c[i + dir]] = [c[i + dir], c[i]]; return { ...x, chain: c }; });
    const name = byKey[d.chain[i]]?.display ?? d.chain[i], rank = i + dir;
    setSaid(`${name} is now ${rank === 0 ? "the primary model" : `backup ${rank}`}`);
  };
  const noModel = a.deterministic || a.stage === null;
  const ceilingPct = d.ceiling != null ? Math.round(d.ceiling * 100) : "";
  const runnable = a.chain.filter((c) => !c.reason).length;     // availability of the SAVED setup, as the router sees it right now
  return (
    <div className="agent-cfg" data-off={!d.enabled || undefined}>
      <div className="agent-cfg-head">
        <div className="grow">
          <div className="name">{a.label} {a.required && <Badge title={a.why_required}><Lock size={11} />Required</Badge>}{noModel && <Badge>No AI model</Badge>}
            {!noModel && a.enabled && <> <Badge tone={runnable ? "ok" : "err"} title={runnable ? undefined : "No model in the saved setup can run right now"}>{runnable ? (runnable === a.chain.length ? "Available" : `Available (${runnable} of ${a.chain.length} models)`) : "Unavailable now"}</Badge></>}</div>
          <div className="xs faint" style={{ marginTop: 2 }}>{a.responsibility}</div>
          {!noModel && <div style={{ marginTop: 2 }}><AgentStatsLine s={a.stats} /></div>}
        </div>
        {a.required
          ? <span className="xs faint" style={{ maxWidth: 220, textAlign: "right" }}>Cannot be turned off</span>
          : <Switch label={`${a.label} agent`} checked={d.enabled} onChange={(v) => onChange((x) => ({ ...x, enabled: v }))} />}
      </div>
      {a.required && <div className="xs faint">{a.why_required}</div>}
      {!d.enabled && <div className="xs" style={{ color: "var(--warn)" }}>If turned off: {a.effect_off}</div>}

      {d.enabled && noModel && <div className="xs faint">Extracts text from PDF and PowerPoint files on this computer, with page and slide references. No request leaves the app for this.</div>}

      {d.enabled && !noModel && (<>
        <ol className="chain" aria-label={`${a.label} models, in the order they are tried`}>
          {d.chain.map((key, i) => {
            const o = byKey[key];
            const why = live[key] ?? o?.unavailable_reason ?? null;
            return (
              <li key={key} className="chain-item">
                <span className="chain-rank">{i === 0 ? "Primary" : `Backup ${i}`}</span>
                <div className="grow">
                  <div className="small"><b>{o?.display ?? key}</b>{" "}
                    <Badge tone={o?.benchmark.state === "passed" ? "ok" : o?.benchmark.state === "failed" || o?.benchmark.state === "deprecated" ? "err" : "warn"}>{o?.benchmark.label ?? "Unknown"}</Badge>
                    {!why && <> <Badge tone="ok">Available now</Badge></>}
                    {o?.benchmark.unstable && <> <Badge tone="warn" title="Often unavailable in the benchmark">Unstable</Badge></>}
                  </div>
                  {o ? <ModelFacts o={o} agent={a} /> : <div className="xs faint mono">{key} (not a model this app can use for this agent)</div>}
                  {why && <div className="xs" style={{ color: "var(--warn)", marginTop: 2 }}>Cannot run now: {why}</div>}
                </div>
                <div className="chain-tools">
                  <button className="btn ghost icon sm" aria-label={`Move ${o?.display ?? key} earlier`} aria-disabled={i === 0 || undefined} onClick={() => move(i, -1)}><ArrowUp size={14} /></button>
                  <button className="btn ghost icon sm" aria-label={`Move ${o?.display ?? key} later`} aria-disabled={i === d.chain.length - 1 || undefined} onClick={() => move(i, 1)}><ArrowDown size={14} /></button>
                  <button className="btn ghost icon sm" aria-label={`Remove ${o?.display ?? key}`} disabled={d.chain.length <= 1} title={d.chain.length <= 1 ? "An agent needs at least one model" : undefined}
                    onClick={() => onChange((x) => ({ ...x, chain: x.chain.filter((k) => k !== key) }))}><X size={14} /></button>
                </div>
              </li>
            );
          })}
        </ol>
        <span className="sr-only" role="status">{said}</span>
        <div className="row wrap" style={{ alignItems: "flex-end" }}>
          <select className="select" style={{ width: 300 }} aria-label={`Add a model to ${a.label}`} value="" disabled={d.chain.length >= info.max_chain || free.length === 0}
            onChange={(e) => e.target.value && onChange((x) => ({ ...x, chain: [...x.chain, e.target.value] }))}>
            <option value="">{d.chain.length >= info.max_chain ? `At most ${info.max_chain} models` : "Add a model…"}</option>
            {Array.from(new Set(free.map((m) => m.provider))).map((p) => {
              const items = free.filter((m) => m.provider === p);
              return items.length ? <optgroup key={p} label={PROVIDER_LABEL[p] ?? p}>{items.map((m) =>
                <option key={m.key} value={m.key} disabled={!m.selectable}>{m.display} — {m.benchmark.label}{m.selectable ? "" : ` (${m.blocked_reason})`}</option>)}</optgroup> : null;
            })}
          </select>
          <span className="xs faint" style={{ flex: 1, minWidth: 200 }}>Only models that accept {a.need} input are listed. The app never swaps a model without telling you.</span>
        </div>
        <div className="row wrap" style={{ alignItems: "flex-end", marginTop: 4 }}>
          <label className="field" style={{ width: 190 }}><span className="label">Max share of daily quota (%)</span>
            <input className="input" type="number" min={5} max={100} placeholder={a.default_ceiling ? `${Math.round(a.default_ceiling * 100)} (default)` : "No limit"} value={ceilingPct}
              onChange={(e) => onChange((x) => ({ ...x, ceiling: e.target.value === "" ? null : Number(e.target.value) / 100 }))} /></label>
          <label className="field" style={{ width: 190 }}><span className="label">Max requests per day</span>
            <input className="input" type="number" min={1} placeholder="No limit" value={d.max_requests_day ?? ""}
              onChange={(e) => onChange((x) => ({ ...x, max_requests_day: e.target.value === "" ? null : Number(e.target.value) }))} /></label>
          <span className="xs faint" style={{ flex: 1, minWidth: 200 }}>Queue priority {a.priority} (lower runs first). When a limit is reached the work waits and resumes after the reset; recording is never stopped.</span>
        </div>
      </>)}
    </div>
  );
}

export function AgentsConfig() {
  const toast = useToast();
  const cfg = usePoll(api.configAgents, 8000, []);
  const info = cfg.data;
  const baseline = useMemo(() => (info ? toDraft(info.agents) : null), [info]);
  const baseOrch = info?.orchestrator.values;
  const baseKey = baseline ? `${JSON.stringify(baseline)}|${stable(baseOrch ?? {})}` : "";
  const [draft, setDraft] = useState<Record<string, AgentDraft> | null>(null);
  const [orch, setOrch] = useState<OrchValues>({});
  const [from, setFrom] = useState<string>("current");
  const [check, setCheck] = useState<AgentsValidation | null>(null);
  const [confirm, setConfirm] = useState<AgentsValidation | null>(null);
  const [leave, setLeave] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  /** What a save applies to: an existing profile of the person's own, or a new one with this name. */
  type Target = { profile?: string; name?: string };
  const [target, setTarget] = useState<Target | null>(null);
  const [naming, setNaming] = useState<null | { mode: "new" | "rename"; text: string; error: string | null }>(null);
  const [deleting, setDeleting] = useState(false);
  const draftKey = draft ? `${JSON.stringify(draft)}|${stable(orch)}` : "";
  const dirty = draft !== null && draftKey !== baseKey;
  const lastBase = useRef("");

  // keep the editor in step with the saved configuration, but never overwrite what the person is editing
  useEffect(() => {
    if (!baseline) return;
    if (draft === null) {
      if (stash && stash.base === baseKey) { setDraft(stash.draft); setOrch(stash.orch); setFrom(stash.from); }     // unsaved edits survive a visit to another Settings section
      else { stash = null; setDraft(baseline); setOrch(baseOrch ?? {}); setFrom("current"); }
    } else if (lastBase.current !== baseKey && draftKey === lastBase.current) { setDraft(baseline); setOrch(baseOrch ?? {}); setFrom("current"); }
    lastBase.current = baseKey;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [baseKey, draft === null]);      // also when the draft was cleared: a profile saved with the very same setup does not change baseKey, and the editor would stay on "Loading…"
  useEffect(() => { if (draft) stash = dirty ? { base: baseKey, draft, orch, from } : null; }, [dirty, draftKey, from, baseKey]);   // eslint-disable-line react-hooks/exhaustive-deps

  // live check of the draft (never calls a provider)
  useEffect(() => {
    if (!draft) return;
    let alive = true;
    const t = setTimeout(() => { api.validateAgents(draft, orch).then((r) => alive && setCheck(r)).catch(() => alive && setCheck(null)); }, 250);
    return () => { alive = false; clearTimeout(t); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [draftKey]);

  if (!info || !draft) return <Card title="Agents and models" icon={<Boxes size={15} />}><div className="small faint">{cfg.error ?? "Loading…"}</div></Card>;

  const presetLabel = (k: string) => info.profiles[k]?.label ?? k;
  const activeUser = info.user_profiles.find((p) => p.key === info.profile) ?? null;     // the profile in use, when it is one of the person's own
  const isUserKey = (k: string) => info.profiles[k]?.kind === "user";
  const replacesActive = !!activeUser && from !== "current";                              // started from another profile, then saved over the one in use
  const startFrom = (key: string) => {
    const p = info.presets[key]; if (!p) return;
    setDraft(Object.fromEntries(info.agents.map((a) => [a.id, { ...(p[a.id] ?? { enabled: true, chain: [] }) }])));
    setOrch({ ...(info.user_profiles.find((u) => u.key === key)?.orchestrator ?? {}) });
    setFrom(key);
  };
  const switchProfile = async (key: string) => {
    try { await api.setProfile(key); setDraft(null); await cfg.reload(); toast("ok", `Now using ${presetLabel(key)}`); }
    catch (e) { toast("err", e instanceof Error ? e.message : "Could not change the profile"); }
  };
  const chooseProfile = (key: string) => { if (key === info.profile) return; if (dirty) setLeave(key); else void switchProfile(key); };
  const patch = (id: string) => (fn: (d: AgentDraft) => AgentDraft) => setDraft((x) => (x ? { ...x, [id]: fn(x[id]) } : x));
  /** Ready-made profile the saved one is based on: a profile of the person's own keeps its own base. */
  const baseForSave = () => (from === "current" ? (activeUser ? activeUser.base : info.profile) : isUserKey(from) ? (info.user_profiles.find((u) => u.key === from)?.base ?? null) : from);

  const save = async (acknowledge: boolean, t: Target) => {
    setSaving(true);
    try {
      const r = await api.applyAgents(draft, baseForSave(), acknowledge, { orchestrator: orch, ...t });
      setConfirm(null); setNaming(null); setTarget(null); setDraft(null); await cfg.reload();
      const label = t.name ?? (t.profile ? info.profiles[t.profile]?.label : null) ?? "your profile";
      toast("ok", r.cancelled_tasks ? `Saved “${label}” and in use. ${r.cancelled_tasks} waiting task${r.cancelled_tasks === 1 ? "" : "s"} of turned-off agents removed.` : `Saved “${label}” and in use`);
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) { setTarget(t); setConfirm({ errors: [], warnings: e.detail.warnings ?? [], effects: e.detail.effects ?? [] }); }
      else {
        const why = e instanceof ApiError && e.detail.errors?.length ? (e.detail.errors as string[]).join(" ") : e instanceof Error ? e.message : "Could not save";
        if (t.name !== undefined && naming) setNaming({ ...naming, error: why }); else toast("err", why);
      }
    } finally { setSaving(false); }
  };
  const tryApply = (t: Target) => {
    const needsReading = (check?.warnings.length ?? 0) + (check?.effects.length ?? 0) > 0;
    if (needsReading || (t.profile && replacesActive)) { setTarget(t); setConfirm({ errors: [], warnings: check?.warnings ?? [], effects: check?.effects ?? [] }); }
    else void save(false, t);
  };
  const blocked = (check?.errors.length ?? 0) > 0 || info.orchestrator.knobs.some((k) => knobProblem(k, orch[k.id]) !== null);
  const nameProblem = (raw: string, exclude?: string): string | null => {
    const name = raw.trim().replace(/\s+/g, " ");
    if (!name) return "Give the profile a name.";
    if (name.length > info.name_max) return `The name can have at most ${info.name_max} characters.`;
    const low = name.toLowerCase();
    if (Object.values(info.profiles).some((p) => p.kind === "preset" && p.label.toLowerCase() === low)) return "This name belongs to a ready-made profile. Choose another one.";
    if (info.user_profiles.some((p) => p.key !== exclude && p.name.toLowerCase() === low)) return "You already have a profile with this name.";
    if (!exclude && info.user_profiles.length >= info.max_user_profiles) return `You can keep at most ${info.max_user_profiles} profiles. Delete one first.`;
    return null;
  };
  const submitName = () => {
    if (!naming) return;
    const problem = nameProblem(naming.text, naming.mode === "rename" ? activeUser?.key : undefined);
    if (problem) { setNaming({ ...naming, error: problem }); return; }
    if (naming.mode === "new") tryApply({ name: naming.text.trim().replace(/\s+/g, " ") });
    else if (activeUser) {
      const name = naming.text.trim().replace(/\s+/g, " ");
      api.renameProfile(activeUser.key, name).then(async () => { setNaming(null); await cfg.reload(); toast("ok", `Renamed to “${name}”`); })
        .catch((e) => setNaming({ ...naming, error: e instanceof Error ? e.message : "Could not rename" }));
    }
  };
  const removeActive = async () => {
    if (!activeUser) return;
    try {
      const r = await api.deleteProfile(activeUser.key);
      setDeleting(false); setDraft(null); await cfg.reload();
      toast("ok", r.now_using ? `Deleted “${activeUser.name}”. Back to ${presetLabel(r.now_using)}.` : `Deleted “${activeUser.name}”`);
    } catch (e) { setDeleting(false); toast("err", e instanceof Error ? e.message : "Could not delete the profile"); }
  };

  return (
    <>
      <Card title="Profiles" icon={<Boxes size={15} />}>
        <div className="xs faint" style={{ marginBottom: 8 }}>A profile is a complete setup: which agents are on, which models each one tries and in what order, and how the orchestrator works. Ready-made profiles never change; make your own and keep as many as you like.</div>
        <div className="profile-pick" role="group" aria-label="Profile in use">
          {[...PRESET_ORDER.filter((k) => info.profiles[k]), ...info.user_profiles.map((p) => p.key)].map((k) => {
            const on = info.profile === k;
            const mine = info.user_profiles.find((p) => p.key === k);
            return (
              <button key={k} aria-pressed={on} className="profile-opt" onClick={() => chooseProfile(k)}>
                <span className="small"><b>{presetLabel(k)}</b>{mine && <> <Badge>Yours</Badge></>}{on && <> <Badge tone="ok">In use</Badge></>}</span>
                <span className="xs faint">{info.profiles[k].description}{mine && mine.agents_off.length ? ` Off: ${mine.agents_off.join(", ")}.` : ""}</span>
              </button>
            );
          })}
          <button className="profile-opt" onClick={() => setNaming({ mode: "new", text: "", error: null })} disabled={info.user_profiles.length >= info.max_user_profiles}>
            <span className="small"><b><Plus size={13} style={{ verticalAlign: "-2px" }} /> New profile</b></span>
            <span className="xs faint">{info.user_profiles.length >= info.max_user_profiles ? `You have ${info.max_user_profiles} profiles, the most you can keep.` : "Start from the setup shown below, adjust it and save it under a name."}</span>
          </button>
        </div>
        {activeUser && (
          <div className="row wrap" style={{ marginTop: 10 }}>
            <span className="small grow">“{activeUser.name}” is in use.</span>
            <Button size="sm" variant="ghost" onClick={() => setNaming({ mode: "rename", text: activeUser.name, error: null })}><Pencil size={14} />Rename</Button>
            <Button size="sm" variant="ghost" onClick={() => setDeleting(true)}><Trash2 size={14} />Delete</Button>
          </div>
        )}
        <div className="xs faint" style={{ marginTop: 10 }}>Switching profile never deletes another one. Every model is on the free tier: there is no paid fallback.</div>
      </Card>

      <Card title="Always on" icon={<Lock size={15} />}>
        {info.system.map((s) => <div key={s.id} className="setting"><div className="grow"><div className="name">{s.label}</div><div className="xs faint" style={{ marginTop: 2 }}>{s.reason}</div></div><Badge tone="ok">Always on</Badge></div>)}
      </Card>

      <OrchestratorCard info={info} orch={orch} onChange={setOrch} />

      <Card title="Agents and models" icon={<Boxes size={15} />} right={dirty ? <Badge tone="warn">Unsaved changes</Badge> : undefined}>
        <div className="row wrap cfg-actions">
          <label className="field" style={{ width: 260 }}><span className="label">Start from</span>
            <select className="select" value={from === "current" ? "" : from} onChange={(e) => e.target.value && startFrom(e.target.value)}>
              <option value="">{info.profile ? `Profile in use (${presetLabel(info.profile)})` : "Profile in use"}</option>
              <optgroup label="Ready-made">{PRESET_ORDER.filter((k) => info.presets[k]).map((k) => <option key={k} value={k}>{presetLabel(k)}</option>)}</optgroup>
              {info.user_profiles.length > 0 && <optgroup label="Yours">{info.user_profiles.filter((p) => info.presets[p.key]).map((p) => <option key={p.key} value={p.key}>{p.name}</option>)}</optgroup>}
            </select></label>
          <span className="spacer" />
          <Button size="sm" variant="ghost" disabled={info.profile === "best" && !dirty} onClick={() => (info.profile === "best" ? (setDraft(baseline), setOrch(baseOrch ?? {}), setFrom("current")) : chooseProfile("best"))}
            title="Go back to the Best Settings profile. The profiles you made are kept."><RotateCcw size={14} />Restore Best Settings</Button>
          <Button size="sm" variant="ghost" disabled={!dirty} onClick={() => { setDraft(baseline); setOrch(baseOrch ?? {}); setFrom("current"); }}><RotateCcw size={14} />Discard changes</Button>
          {activeUser && <Button size="sm" variant="primary" busy={saving} disabled={!dirty || blocked} onClick={() => tryApply({ profile: activeUser.key })}><Save size={14} />Save “{activeUser.name}”</Button>}
          <Button size="sm" variant={activeUser ? "" : "primary"} disabled={blocked || info.user_profiles.length >= info.max_user_profiles} onClick={() => setNaming({ mode: "new", text: "", error: null })}><Plus size={14} />Save as new profile…</Button>
        </div>

        {check && check.errors.length > 0 && <div className="callout err" role="alert" style={{ marginBottom: 10 }}><AlertTriangle size={16} /><div className="stack" style={{ gap: 4 }}>{check.errors.map((m) => <span key={m}>{m}</span>)}</div></div>}
        {check && check.warnings.length > 0 && (
          <details className="callout" style={{ marginBottom: 10 }}>
            <summary><AlertTriangle size={16} /><span>{check.warnings.length} thing{check.warnings.length === 1 ? "" : "s"} to know about this setup <span className="faint">(select to read)</span></span></summary>
            <div className="stack" style={{ gap: 6 }}>{check.warnings.map((m) => <span key={m}>{m}</span>)}</div>
          </details>
        )}

        {info.agents.map((a) => <AgentRow key={a.id} a={a} d={draft[a.id] ?? { enabled: true, chain: [] }} info={info} onChange={patch(a.id)} />)}
        <div className="xs faint" style={{ marginTop: 12 }}>Models are tried in the order shown; a backup is used only after the one above it is unavailable or out of quota, and the switch is recorded in the lesson log. “Not evaluated” means the model was never tested for this task: it can be chosen, but its quality is unknown. “Default under evaluation” is the same, for a model Best Settings uses on purpose so that its real quality can be judged; it is never shown as tested until it is. Models whose free tier is not verified are listed but locked.</div>
      </Card>

      {naming && !confirm && (
        <Modal title={naming.mode === "rename" ? "Rename this profile" : "Save as a new profile"} onClose={() => setNaming(null)}
          actions={<><Button variant="ghost" onClick={() => setNaming(null)}>Cancel</Button><Button variant="primary" busy={saving} onClick={submitName}>{naming.mode === "rename" ? "Rename" : "Save and use"}</Button></>}>
          <div className="stack" style={{ gap: 10 }}>
            <Field label="Profile name">
              <input className="input" autoFocus maxLength={info.name_max + 20} value={naming.text} aria-invalid={naming.error ? true : undefined}
                onChange={(e) => setNaming({ ...naming, text: e.target.value, error: null })} onKeyDown={(e) => e.key === "Enter" && submitName()} />
            </Field>
            {naming.error && <div className="small" role="alert" style={{ color: "var(--err)" }}>{naming.error}</div>}
            {naming.mode === "new" && <div className="xs faint">The agents, models and orchestrator settings shown on this page are saved under this name and used right away. Your other profiles are not touched.</div>}
          </div>
        </Modal>
      )}
      {deleting && activeUser && (
        <Modal title={`Delete “${activeUser.name}”?`} onClose={() => setDeleting(false)}
          actions={<><Button variant="ghost" onClick={() => setDeleting(false)}>Keep it</Button><Button variant="danger" onClick={removeActive}>Delete profile</Button></>}>
          <div className="small">This removes the profile from this computer, with its agents, models and orchestrator settings, and cannot be undone. It is the one in use, so the app goes back to {presetLabel("best")}. Your other profiles are not touched.{dirty ? " Your unsaved changes are lost." : ""}</div>
        </Modal>
      )}
      {confirm && (
        <Modal title="Apply this configuration?" onClose={() => { setConfirm(null); setTarget(null); }}
          actions={<><Button variant="ghost" onClick={() => { setConfirm(null); setTarget(null); }}>Go back</Button><Button variant="primary" busy={saving} onClick={() => save(true, target ?? {})}>Apply anyway</Button></>}>
          <div className="stack" style={{ gap: 10 }}>
            {target?.profile && replacesActive && <div className="small">This replaces what “{activeUser?.name}” had saved{activeUser?.updated_at ? ` (${new Date(activeUser.updated_at * 1000).toLocaleString("en-GB")})` : ""} with the setup you started from.</div>}
            {confirm.effects.length > 0 && <div><div className="label-caps">What will stop</div>{confirm.effects.map((m) => <div key={m} className="small" style={{ marginTop: 4 }}>{m}</div>)}</div>}
            {confirm.warnings.length > 0 && <div><div className="label-caps">Things to know</div>{confirm.warnings.map((m) => <div key={m} className="small" style={{ marginTop: 4 }}>{m}</div>)}</div>}
          </div>
        </Modal>
      )}
      {leave && (
        <Modal title="Discard your unsaved changes?" onClose={() => setLeave(null)} actions={<><Button variant="ghost" onClick={() => setLeave(null)}>Keep editing</Button><Button variant="primary" onClick={() => { const k = leave; setLeave(null); void switchProfile(k); }}>Discard and switch</Button></>}>
          <div className="small">You changed agents or models without saving. Switching to {presetLabel(leave)} drops those changes.</div>
        </Modal>
      )}
    </>
  );
}
