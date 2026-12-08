import { useState } from "react";
import { AlertTriangle, Gauge, Pencil, RotateCcw } from "lucide-react";
import { api } from "../api";
import type { AttemptRow, GeminiModelUsage, UsageAgg, UsageDashboard as Dash } from "../types";
import type { Go } from "../routes";
import { gateWhy } from "../gate";
import { accountModelLine } from "./ProviderAccounts";
import { Badge, Button, Card, Progress, Segmented, usePoll, useToast } from "../ui";

const f = (n: number) => Math.round(n).toLocaleString("en-GB");
const clock = (ts: number) => new Date(ts * 1000).toLocaleTimeString("en-GB");
const left = (s: number) => `${Math.floor(s / 3600)} h ${String(Math.floor((s % 3600) / 60)).padStart(2, "0")} min`;
const pct = (used: number, cap: number | null | undefined) => (cap ? Math.min(100, (used / cap) * 100) : 0);
const tone = (p: number): "warn" | "err" | "" => (p >= 100 ? "err" : p >= 80 ? "warn" : "");
const AGENT_LABEL: Record<string, string> = { audio: "Audio", writing: "Writing", vision: "Vision", quality: "Quality", correction: "Correction", assistant: "Assistant", document: "Document", unknown: "Not attributed" };

function Stat({ label, value, sub, wide }: { label: string; value: React.ReactNode; sub?: React.ReactNode; wide?: boolean }) {
  return <div className={`ustat ${wide ? "wide" : ""}`}><div className="xs faint">{label}</div><div className="ustat-v tnum">{value}</div>{sub && <div className="xs faint">{sub}</div>}</div>;
}

/** Tokens exist only when the provider reported them: otherwise "not reported", never an estimate. */
function tokenCell(a: UsageAgg) {
  if (a.calls_with_tokens === 0) return <span className="faint">{a.attempts ? "Not reported" : "—"}</span>;
  return <><span className="tnum">{f(a.in_tokens)}</span> in · <span className="tnum">{f(a.out_tokens)}</span> out{a.calls_without_tokens > 0 && <span className="faint xs"> ({a.calls_with_tokens} of {a.calls_with_tokens + a.calls_without_tokens} calls)</span>}</>;
}
const errCell = (a: UsageAgg) => {
  const parts = [a.n429 ? `429 ×${a.n429}` : null, a.n503 ? `503 ×${a.n503}` : null, a.timeouts ? `timeout ×${a.timeouts}` : null, a.invalid_outputs ? `invalid answer ×${a.invalid_outputs}` : null,
    a.other_http_errors ? `other HTTP ×${a.other_http_errors}` : null, a.network_errors ? `network ×${a.network_errors}` : null].filter(Boolean);
  return parts.length ? <span style={{ color: "var(--warn)" }}>{parts.join(" · ")}</span> : <span className="faint">none</span>;
};
const CLASS_LABEL: Record<string, string> = { provider_unavailable: "Provider unavailable", rate_limited: "Rate limited", quota_exhausted: "Quota exhausted", timeout: "Timeout", network: "Network",
  auth: "Key rejected", invalid_request: "Request rejected", invalid_output: "Invalid answer", payment_required: "Payment required", provider_error: "Provider error" };

function GeminiModel({ m, safety, onSaved }: { m: GeminiModelUsage; safety: number; onSaved: () => void }) {
  const toast = useToast();
  const [edit, setEdit] = useState(false);
  const [v, setV] = useState<{ rpm: string; tpm: string; rpd: string }>({ rpm: "", tpm: "", rpd: "" });
  const L = m.limits;
  const open = () => { setV({ rpm: String(L.rpm ?? ""), tpm: String(L.tpm ?? ""), rpd: String(L.rpd ?? "") }); setEdit(true); };
  const num = (s: string) => (s.trim() === "" ? undefined : Math.round(Number(s)));
  const valid = [v.rpm, v.tpm, v.rpd].every((s) => s.trim() === "" || (Number.isFinite(Number(s)) && Number(s) >= 1)) && [v.rpm, v.tpm, v.rpd].some((s) => s.trim() !== "");
  const save = async () => {
    try { await api.setModelLimits("gemini", m.model, { rpm: num(v.rpm), tpm: num(v.tpm), rpd: num(v.rpd) }); setEdit(false); onSaved(); toast("ok", `Limits of ${m.display} saved`); }
    catch (e) { toast("err", e instanceof Error ? e.message : "Could not save the limits"); }
  };
  const reset = async () => {
    try { await api.resetModelLimits("gemini", m.model); setEdit(false); onSaved(); toast("ok", `Limits of ${m.display} restored to the built-in values`); }
    catch (e) { toast("err", e instanceof Error ? e.message : "Could not restore the limits"); }
  };
  const rpmP = pct(m.rpm_used, L.rpm), tpmP = pct(m.tpm_used, L.tpm), rpdP = pct(m.rpd_used, m.rpd_stop_at);
  return (
    <div className="qmodel">
      <div className="row wrap">
        <div className="grow" style={{ minWidth: 0 }}><div className="small"><b>{m.display}</b></div><div className="xs faint mono selectable">{m.model}</div></div>
        <Badge tone={m.tone === "ok" ? "ok" : m.tone === "warn" ? "warn" : m.tone === "err" ? "err" : ""} title={m.status}>{m.status.length > 46 ? `${m.status.slice(0, 44)}…` : m.status}</Badge>
        <Button size="sm" variant="ghost" onClick={() => (edit ? setEdit(false) : open())} aria-expanded={edit}><Pencil size={13} />Limits</Button>
      </div>
      <div className="qmeters">
        <div><div className="xs faint">Requests / minute</div><Progress value={rpmP} tone={tone(rpmP)} label={`Requests per minute used, ${m.model}`} /><div className="xs tnum">{m.rpm_used} / {L.rpm ?? "?"}</div></div>
        <div><div className="xs faint">Tokens / minute{m.tpm_includes_estimates ? " (incl. estimate)" : ""}</div><Progress value={tpmP} tone={tone(tpmP)} label={`Tokens per minute used, ${m.model}`} /><div className="xs tnum">{f(m.tpm_used)} / {L.tpm ? f(L.tpm) : "?"}</div></div>
        <div><div className="xs faint">Requests today</div><Progress value={rpdP} tone={tone(rpdP)} label={`Requests today used, ${m.model}`} /><div className="xs tnum">{m.rpd_used} / {L.rpd ?? "?"} · {m.rpd_remaining ?? "?"} left{m.rpd_stop_at != null && m.rpd_stop_at < (L.rpd ?? 0) ? ` · app stops at ${m.rpd_stop_at}` : ""}</div></div>
      </div>
      <div className="xs faint" style={{ marginTop: 6 }}>
        Tokens today: {tokenCell(m)} · Errors: {errCell(m)}{m.last_error ? ` · last ${m.last_error.http ? `HTTP ${m.last_error.http}` : m.last_error.code ?? "error"} at ${clock(m.last_error.at)}` : ""}
        {m.limits.source === "user" && <> · <Badge title="You changed these limits">Edited limits</Badge></>}
      </div>
      {edit && (
        <div className="row wrap" style={{ alignItems: "flex-end", marginTop: 10 }}>
          {(["rpm", "tpm", "rpd"] as const).map((k) => (
            <label key={k} className="field" style={{ width: 150 }}><span className="label">{k === "rpm" ? "Requests / min" : k === "tpm" ? "Tokens / min" : "Requests / day"}</span>
              <input className="input" type="number" min={1} value={v[k]} onChange={(e) => setV((x) => ({ ...x, [k]: e.target.value }))} /></label>
          ))}
          <Button size="sm" variant="primary" disabled={!valid} onClick={save}>Save</Button>
          <Button size="sm" variant="ghost" disabled={m.limits.source !== "user"} onClick={reset}><RotateCcw size={13} />Built-in values</Button>
          <div className="xs faint" style={{ flexBasis: "100%" }}>Google can change limits per project. Enter what AI Studio shows for your project; the app keeps a safety margin of {Math.round((1 - safety) * 100)}% below them.</div>
        </div>
      )}
    </div>
  );
}

function AgentTable({ rows, unit }: { rows: (UsageAgg & { agent: string })[]; unit: "tokens" | "neurons" }) {
  if (!rows.length) return <div className="xs faint">No call today.</div>;
  return (
    <table className="table compact">
      <thead><tr><th>Agent</th><th>Calls</th><th>{unit === "tokens" ? "Tokens" : "Neurons"}</th><th>Errors</th></tr></thead>
      <tbody>{rows.map((r) => (
        <tr key={r.agent}><td className="small">{AGENT_LABEL[r.agent] ?? r.agent}</td><td className="tnum small">{r.attempts}</td>
          <td className="small">{unit === "tokens" ? tokenCell(r) : <><span className="tnum">{f(r.neurons_measured)}</span> measured · <span className="tnum">{f(r.neurons_estimated)}</span> estimated</>}</td><td className="small">{errCell(r)}</td></tr>))}</tbody>
    </table>
  );
}

function CallsTable({ rows }: { rows: AttemptRow[] }) {
  if (!rows.length) return <div className="small faint">No model call yet. Calls appear here as soon as a provider is asked, including failed and repeated attempts.</div>;
  return (
    <div className="calls-scroll" tabIndex={0} role="region" aria-label="Recent model calls (scrollable)">
      <table className="table compact">
        <thead><tr><th>Time</th><th>Agent</th><th>Provider · model</th><th>Task</th><th>Result</th><th>Latency</th><th>Consumption</th></tr></thead>
        <tbody>{rows.map((c) => (
          <tr key={c.id}>
            <td className="xs tnum">{clock(c.ts)}</td>
            <td className="small">{AGENT_LABEL[c.agent ?? "unknown"] ?? c.agent}</td>
            <td className="small"><span style={{ textTransform: "capitalize" }}>{c.provider}</span> · <span className="mono xs">{c.model}</span>{c.is_mock && <> <Badge tone="mock">test</Badge></>}{c.fallback_from && <div className="xs faint">backup after {c.fallback_from}</div>}</td>
            <td className="xs tnum">{c.task_id ? `#${c.task_id}${c.attempt ? ` · try ${c.attempt}` : ""}` : "—"}</td>
            <td className="small">{c.ok ? <Badge tone="ok">OK</Badge> : <><Badge tone={c.http_status === 429 || c.http_status === 503 || c.error_class === "timeout" || c.error_class === "invalid_output" ? "warn" : "err"} title={c.error ?? c.error_code ?? undefined}>{c.error_class === "invalid_output" ? "Invalid answer" : c.http_status ? `HTTP ${c.http_status}` : c.error_code ?? "Failed"}</Badge>
              {c.error_class && c.error_class !== "invalid_output" && <div className="xs faint">{CLASS_LABEL[c.error_class] ?? c.error_class}</div>}</>}</td>
            <td className="xs tnum">{c.seconds != null ? `${c.seconds.toFixed(1)} s` : "—"}</td>
            <td className="xs">{c.provider === "cloudflare"
              ? (c.neurons != null ? <><span className="tnum">{f(c.neurons)}</span> Neurons <span className="faint">({c.neurons_source ?? "n/a"})</span></> : <span className="faint">Neurons not recorded</span>)
              : c.is_mock
                ? <span className="faint">No quota used</span>
                : (c.usage_source === "measured" ? <><span className="tnum">{f(c.in_tokens ?? 0)}</span> in · <span className="tnum">{f(c.out_tokens ?? 0)}</span> out <span className="faint">(measured)</span></> : <span className="faint">Tokens not reported</span>)}</td>
          </tr>))}</tbody>
      </table>
    </div>
  );
}

const pctOf = (x: number | null) => (x == null ? "—" : `${Math.round(x * 100)}%`);

/** Per agent, over every recorded attempt: how many requests it needed per task, how many failed, how large its requests were. */
function AgentsOverview({ agents }: { agents: Dash["agents"] }) {
  const rows = Object.entries(agents);
  if (!rows.length) return <div className="small faint">No model request yet.</div>;
  return (
    <table className="table compact">
      <thead><tr><th>Agent</th><th>Requests</th><th>Failed</th><th>Success</th><th>Requests per task</th><th>Avg input tokens</th><th>Backup used</th><th>Avg latency</th></tr></thead>
      <tbody>{rows.map(([id, s]) => (
        <tr key={id}><td className="small">{AGENT_LABEL[id] ?? id}</td><td className="tnum small">{s.attempts}</td><td className="small">{s.failed ? <span style={{ color: "var(--warn)" }}>{s.failed}</span> : <span className="faint">0</span>} <span className="xs">{errCell(s)}</span></td>
          <td className="tnum small">{pctOf(s.success_rate)}</td><td className="tnum small">{s.calls_per_task ?? "—"}</td>
          <td className="tnum small">{s.avg_in_tokens != null ? f(s.avg_in_tokens) : <span className="faint">Not reported</span>}</td><td className="tnum small">{s.fallbacks}</td><td className="tnum small">{s.avg_seconds != null ? `${s.avg_seconds} s` : "—"}</td></tr>))}</tbody>
    </table>
  );
}

const HEAD_TONE = { ok: "", warn: "", err: "err", mute: "" } as const;

/** One card per provider, same layout as Cloudflare and Google: status, the numbers in the provider's own unit, by model, by agent.
 *  Router9 counts credits, BlazeAPI tokens, BazaarLink requests: never added to the others. */
function ProviderUsageCard({ p, go }: { p: Dash["others"][number]; go?: Go }) {
  const t = p.today, acc = p.account;
  const r9 = acc?.provider === "router9" ? acc : null, bz = acc && acc.provider !== "router9" ? acc : null;
  const used = r9 && r9.credits.allowance != null && r9.credits.remaining != null ? ((r9.credits.allowance - r9.credits.remaining) / r9.credits.allowance) * 100 : bz ? pct(bz.allowance.used, bz.allowance.limit) : null;
  const reset = p.reset.seconds != null ? `resets in ${left(p.reset.seconds)} (${p.reset.label})` : p.reset.label;
  const off = !p.enabled;
  return (
    <Card title={p.display} icon={<Gauge size={15} />} right={<Badge tone={off ? "" : p.headline.tone === "ok" ? "ok" : p.headline.tone === "err" ? "err" : p.headline.tone === "warn" ? "warn" : ""}>{off ? "Turned off" : p.headline.tone === "ok" ? "On" : p.headline.tone === "mute" ? "Locked" : "On · blocked"}</Badge>}>
      <div className={`callout ${HEAD_TONE[p.headline.tone]} ${p.headline.tone === "ok" || p.headline.tone === "mute" ? "info" : ""}`} style={{ marginBottom: 12 }}>
        <AlertTriangle size={16} />
        <div className="stack" style={{ gap: 6 }}>
          <span>{p.headline.text}</span>
          {go && !off && (p.key_stored === false || p.headline.tone === "err" || p.headline.tone === "warn") && <div><Button size="sm" onClick={() => go({ name: "settings", section: "providers" })}>Open AI providers</Button></div>}
        </div>
      </div>
      <div className="ustats">
        {r9 && <>
          <Stat label="Free credits left (shared account allowance)" value={r9.credits.remaining != null ? `${f(r9.credits.remaining)} / ${r9.credits.allowance != null ? f(r9.credits.allowance) : "?"}` : "Not reported"}
            sub={`${reset} · the app stops below ${f(r9.credits.stop_below)}`} wide />
          <Stat label="4-hour window" value={r9.window.remaining != null ? `${r9.window.remaining} / ${r9.window.limit}` : `${r9.window.sent_local_4h} sent / ${r9.window.limit}`} sub={`the app uses at most ${r9.window.safe_limit}`} />
          <Stat label="Prepaid balance" value={r9.prepaid.balance_credits != null ? f(r9.prepaid.balance_credits) : "Unknown"} sub="must stay 0: it is never spent" />
        </>}
        {bz && <>
          <Stat label="Free tokens used today (shared by every free route and key)" value={`${f(bz.allowance.used)} / ${f(bz.allowance.limit)}`} sub={`${reset} · the app stops at ${f(bz.allowance.stop_at)}`} wide />
          <Stat label="Requests / minute" value={`${bz.window.sent_last_minute} / ${bz.window.limit}`} sub={`the app uses at most ${bz.window.safe_limit}`} />
          <Stat label="Plan" value={bz.plan ?? "Unknown"} sub={bz.verified ? `checked ${new Date((bz.verified_at ?? 0) * 1000).toLocaleTimeString("en-GB")}` : "not verified yet"} />
        </>}
        <Stat label="Requests today" value={f(t.attempts)} sub={!acc ? reset : `${t.ok} ok · ${t.failed} failed`} />
        <Stat label={`Tokens today (this app)`} value={t.calls_with_tokens ? `${f(t.in_tokens)} in · ${f(t.out_tokens)} out` : "Not reported"} sub={t.calls_with_tokens ? "measured by the provider" : undefined} />
      </div>
      {used != null && <div style={{ margin: "10px 0 4px" }}><Progress label={`${p.display} quota used`} value={used} tone={tone(used / 0.9)} /></div>}
      <div className="label-caps" style={{ marginTop: 14 }}>By model</div>
      <table className="table compact" style={{ marginTop: 6 }}>
        <thead><tr><th>Model</th><th>Calls</th><th>Tokens</th><th>Errors</th><th>Avg latency</th></tr></thead>
        <tbody>{p.models.map((m) => (
          <tr key={m.model}><td className="small">{m.display}<div className="xs faint mono">{m.model}</div><div className="xs faint">{accountModelLine(acc, m.model) ?? m.status}</div></td>
            <td className="tnum small">{m.attempts}</td><td className="small">{tokenCell(m)}</td><td className="small">{errCell(m)}</td><td className="tnum small">{m.avg_seconds != null ? `${m.avg_seconds} s` : "—"}</td></tr>))}
          {p.models.length === 0 && <tr><td colSpan={5} className="small faint">No model is available from this provider yet.</td></tr>}</tbody>
      </table>
      <div className="label-caps" style={{ marginTop: 14 }}>By agent</div><div style={{ marginTop: 6 }}><AgentTable rows={p.by_agent} unit="tokens" /></div>
      {acc && <div className="xs faint" style={{ marginTop: 10 }}><AlertTriangle size={12} style={{ verticalAlign: "-2px" }} /> {acc.warning}</div>}
      <details style={{ marginTop: 10 }}><summary className="xs faint" style={{ cursor: "pointer" }}>Integration notes</summary><div className="xs faint selectable" style={{ marginTop: 6 }}>{p.status}</div></details>
    </Card>
  );
}

/** Providers side by side in meaning, never in sum: Cloudflare is measured in Neurons, the others in requests and tokens. */
export function UsageDashboard({ go }: { go?: Go }) {
  const u = usePoll(() => api.usage(), 4000, []);
  const [filter, setFilter] = useState<string>("all");
  const d: Dash | null = u.data;
  if (!d) return <Card title="Provider usage" icon={<Gauge size={15} />}><div className="small faint">{u.error ?? "Loading…"}</div></Card>;
  const cf = d.cloudflare, gm = d.gemini, n = cf.neurons;
  const calls = d.calls.filter((c) => filter === "all" || c.provider === filter);
  return (
    <>
      <Card title="Cloudflare Workers AI" icon={<Gauge size={15} />} right={<Badge tone={cf.enabled ? "ok" : ""}>{cf.enabled ? "On" : "Turned off"}</Badge>}>
        {!cf.configured ? <div className="small faint">{cf.enabled ? "No Cloudflare account is configured yet. Add its key under AI providers." : "Turned off in Settings. The saved key is kept; no request is sent."}</div> : n && (<>
          <div className="ustats">
            <Stat label="Neurons used today" value={`${f(n.used)} / ${f(n.allocation)}`} sub={`${n.percent}% · resets in ${left(cf.reset.seconds)} (${cf.reset.label})`} wide />
            <Stat label="Measured" value={f(n.measured)} sub="reported by Cloudflare" />
            <Stat label="Estimated" value={f(n.estimated)} sub="official prices, +10%" />
            <Stat label="Reserved" value={f(n.reserved)} sub="requests in flight" />
            <Stat label="Remaining" value={f(n.remaining_before_stop)} sub={`until the stop at ${Math.round(n.thresholds.hard_stop * 100)}%`} />
          </div>
          <div style={{ margin: "10px 0 14px" }}><Progress label="Cloudflare Neurons used today" value={n.percent} tone={n.percent >= n.thresholds.hard_stop * 100 ? "err" : n.percent >= n.thresholds.warn * 100 ? "warn" : ""} /></div>
          <div className="label-caps">By model</div>
          <table className="table compact" style={{ marginTop: 6 }}>
            <thead><tr><th>Model</th><th>Calls</th><th>Neurons</th><th>Errors</th><th>Avg latency</th></tr></thead>
            <tbody>{cf.models.filter((m) => m.attempts > 0).map((m) => (
              <tr key={m.model}><td className="small">{m.display}<div className="xs faint mono">{m.model}</div></td><td className="tnum small">{m.attempts}</td>
                <td className="small"><span className="tnum">{f(m.neurons_measured)}</span> measured · <span className="tnum">{f(m.neurons_estimated)}</span> estimated</td><td className="small">{errCell(m)}</td><td className="tnum small">{m.avg_seconds != null ? `${m.avg_seconds} s` : "—"}</td></tr>))}
              {cf.models.every((m) => m.attempts === 0) && <tr><td colSpan={5} className="small faint">No Cloudflare call today.</td></tr>}</tbody>
          </table>
          <div className="label-caps" style={{ marginTop: 14 }}>By agent</div><div style={{ marginTop: 6 }}><AgentTable rows={cf.by_agent} unit="neurons" /></div>
        </>)}
      </Card>

      <Card title="Google AI Studio" icon={<Gauge size={15} />} right={<Badge tone={!gm.enabled ? "" : gm.gate.open ? "ok" : "err"}>{!gm.enabled ? "Turned off" : gm.gate.open ? "On" : "Blocked: billing protection"}</Badge>}>
        {gm.enabled && !gm.gate.open && (
          <div className="callout err" style={{ marginBottom: 12 }}><AlertTriangle size={16} /><div className="stack" style={{ gap: 6 }}><span>{gm.gate.message}. {gateWhy(gm.gate)} No request is sent to Google while the protection is closed; it opens only when you declare, under AI providers, that the project has no billing account.</span>{go && <div><Button size="sm" onClick={() => go({ name: "settings", section: "providers" })}>Open AI providers</Button></div>}</div></div>
        )}
        {!gm.enabled && <div className="small faint" style={{ marginBottom: 12 }}>Turned off in Settings. The saved key is kept; no request is sent.</div>}
        <div className="ustats">
          <Stat label="Requests today" value={f(gm.today.attempts)} sub={`resets in ${left(gm.reset.seconds)} (${gm.reset.label})`} wide />
          <Stat label="Input tokens" value={gm.today.calls_with_tokens ? f(gm.today.in_tokens) : "Not reported"} sub={gm.today.calls_with_tokens ? "measured" : undefined} />
          <Stat label="Output tokens" value={gm.today.calls_with_tokens ? f(gm.today.out_tokens) : "Not reported"} sub={gm.today.calls_with_tokens ? "measured" : undefined} />
          <Stat label="Failed requests" value={`${gm.today.failed}`} sub={`429 ×${gm.today.n429} · 503 ×${gm.today.n503} · other ×${gm.today.failed - gm.today.n429 - gm.today.n503}`} />
        </div>
        <div className="label-caps" style={{ marginTop: 14 }}>Quota by model</div>
        <div className="stack" style={{ gap: 10, marginTop: 8 }}>{gm.models.map((m) => <GeminiModel key={m.model} m={m} safety={gm.safety} onSaved={u.reload} />)}</div>
        <div className="label-caps" style={{ marginTop: 16 }}>By agent</div><div style={{ marginTop: 6 }}><AgentTable rows={gm.by_agent} unit="tokens" /></div>
        <div className="xs faint" style={{ marginTop: 10 }}>The app waits below each limit (safety margin {Math.round((1 - gm.safety) * 100)}%). A 429 or 503 pauses only that model, honours Retry-After, and the work stays queued. A retry counts as a request.</div>
      </Card>

      {(d.others ?? []).map((p) => <ProviderUsageCard key={p.provider} p={p} go={go} />)}

      <Card title="Agents" icon={<Gauge size={15} />}>
        <AgentsOverview agents={d.agents ?? {}} />
        <div className="xs faint" style={{ marginTop: 10 }}>Over every attempt recorded so far. A failed attempt is a failed request, never a successful one; an answer that arrived but could not be used counts as failed too, with its tokens.</div>
      </Card>

      <Card title="Recent model calls" icon={<Gauge size={15} />} right={<Segmented label="Provider filter" value={filter} onChange={setFilter} options={[{ id: "all", label: "All" }, { id: "cloudflare", label: "Cloudflare" }, { id: "gemini", label: "Google" }, ...(d.others ?? []).map((p) => ({ id: p.provider, label: p.display }))]} />}>
        <CallsTable rows={calls} />
        <div className="xs faint" style={{ marginTop: 10 }}>One row per attempt. Cloudflare consumption is in Neurons, Router9 in credits, the others in tokens; they are never added together. A value the provider did not report is shown as not reported.</div>
      </Card>
    </>
  );
}
