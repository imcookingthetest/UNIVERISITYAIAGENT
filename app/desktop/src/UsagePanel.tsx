import { Gauge } from "lucide-react";
import { api } from "./api";
import { gateWhy } from "./gate";
import { Badge, usePoll } from "./ui";

const DOT = "·";
const n = (v: number) => Math.round(v).toLocaleString("en-US");

/** Resource monitor of one lesson. Cloudflare is counted in Neurons, Gemini in requests and tokens: the two are never added together.
 *  Every number is a sum over saved model attempts; a value the provider did not report is shown as not reported, never estimated here. */
export function UsagePanel({ sid }: { sid: string }) {
  const trace = usePoll(() => api.trace(sid), 4000, [sid]);
  const usage = usePoll(() => api.usage(sid, 500), 5000, [sid]);
  const tasks = trace.data?.tasks ?? [];
  const u = usage.data;
  const calls = u?.calls ?? [];
  const real = calls.filter((c) => !c.is_mock), test = calls.length - real.length;
  const cfCalls = real.filter((c) => c.provider === "cloudflare"), gmCalls = real.filter((c) => c.provider === "gemini");
  const okN = real.filter((c) => c.ok).length, failN = real.length - okN;
  const gmTok = gmCalls.filter((c) => c.usage_source === "measured");
  const tin = gmTok.reduce((s, c) => s + (c.in_tokens ?? 0), 0), tout = gmTok.reduce((s, c) => s + (c.out_tokens ?? 0), 0);
  const cfNeurons = cfCalls.filter((c) => c.neurons != null);
  const measuredN = cfNeurons.filter((c) => c.neurons_source === "measured").reduce((s, c) => s + (c.neurons ?? 0), 0);
  const estimatedN = cfNeurons.filter((c) => c.neurons_source !== "measured").reduce((s, c) => s + (c.neurons ?? 0), 0);
  const rate = gmCalls.filter((c) => !c.ok && (c.http_status === 429 || c.http_status === 503)).length;
  const timed = real.filter((c) => c.seconds !== null && c.ok);
  const avg = timed.length ? timed.reduce((s, c) => s + (c.seconds ?? 0), 0) / timed.length : null;
  const slowest = timed.length ? Math.max(...timed.map((c) => c.seconds ?? 0)) : null;
  const done = tasks.filter((t) => t.state === "done").length, wait = tasks.filter((t) => t.state === "pending").length, bad = tasks.filter((t) => t.state === "failed").length;
  const cf = u?.cloudflare.neurons, gm = u?.gemini;
  const bars = [...real].reverse().slice(-18);
  const top = Math.max(1, ...bars.map((c) => c.seconds ?? 0));
  const chart = timed.length >= 2;

  return (
    <section className="ac usage" aria-label="Model usage in this lesson">
      <div className="ac-head"><Gauge size={15} /><span>Model usage</span><span className="spacer" />{test > 0 && <Badge tone="mock" title="Calls answered by the built-in test provider: no real model, no quota">{test} test {test === 1 ? "call" : "calls"}</Badge>}</div>
      {real.length === 0 ? (
        <div className="small faint">No real model call in this lesson yet. Usage appears here once a provider answers.</div>
      ) : (
        <dl className="kv">
          <dt>Model attempts</dt><dd>{okN} ok{failN > 0 && <span className="err-text"> {DOT} {failN} failed</span>}<span className="faint xs"> {DOT} a retry counts</span></dd>
          {cfCalls.length > 0 && <><dt>Cloudflare <span className="faint xs">(Neurons)</span></dt><dd>{cfNeurons.length === 0 ? <span className="faint">Not recorded</span> : <><span className="tnum">{n(measuredN + estimatedN)}</span> <span className="faint xs">{n(measuredN)} measured {DOT} {n(estimatedN)} estimated</span></>}</dd></>}
          {gmCalls.length > 0 && <><dt>Gemini <span className="faint xs">(tokens)</span></dt><dd>{gmTok.length === 0 ? <span className="faint">Not reported by the provider</span> : <><span className="tnum">{n(tin)}</span> in {DOT} <span className="tnum">{n(tout)}</span> out <Badge tone="ok" title="Counted by the provider">Measured</Badge>{gmTok.length < gmCalls.length && <span className="faint xs"> {gmTok.length} of {gmCalls.length} calls</span>}</>}{rate > 0 && <span className="err-text"> {DOT} {rate} rate-limit {rate === 1 ? "error" : "errors"}</span>}</dd></>}
          <dt>Latency</dt><dd>{avg === null ? <span className="faint">No timing saved</span> : <><span className="tnum">{avg.toFixed(1)} s</span> average</>}</dd>
        </dl>
      )}
      <dl className="kv">
        <dt>Tasks</dt><dd><span className="tnum">{done}</span> done {DOT} <span className="tnum">{wait}</span> waiting{bad > 0 && <span className="err-text"> {DOT} {bad} failed</span>}</dd>
        <dt>Neurons today <span className="faint xs">(Cloudflare, UTC day)</span></dt><dd>{cf ? <><span className="tnum">{n(cf.used)}</span> of <span className="tnum">{n(cf.allocation)}</span> <span className="faint xs">stops at {n(cf.remaining_before_stop)} more</span></> : <span className="faint">{u && !u.cloudflare.enabled ? "Turned off in Settings" : "No Cloudflare account configured"}</span>}</dd>
        <dt>Gemini today <span className="faint xs">(Pacific day)</span></dt><dd>{gm ? (!gm.enabled ? <span className="faint">Turned off in Settings</span> : !gm.gate.open ? <span className="faint" title={gateWhy(gm.gate)}>Blocked: billing protection closed</span> : <><span className="tnum">{n(gm.today.attempts)}</span> requests <span className="faint xs">{gm.today.n429 + gm.today.n503 > 0 ? `${gm.today.n429 + gm.today.n503} rate-limit errors` : ""}</span></>) : <span className="faint">…</span>}</dd>
      </dl>
      {chart && (
        <div className="ac-bars" role="img" aria-label={`Duration of the last ${bars.length} model calls: average ${avg?.toFixed(1)} s, slowest ${slowest?.toFixed(1)} s`}>
          {bars.map((c, i) => <span key={i} className={`b ${c.ok ? "ok" : "bad"}`} style={{ height: `${Math.max(4, ((c.seconds ?? 0) / top) * 26)}px` }} title={`${c.provider} ${DOT} ${c.model} ${DOT} ${c.seconds !== null ? `${c.seconds.toFixed(1)} s` : "no timing"} ${DOT} ${c.ok ? "ok" : c.http_status ? `HTTP ${c.http_status}` : c.error_code ?? "failed"}`} />)}
        </div>
      )}
    </section>
  );
}
