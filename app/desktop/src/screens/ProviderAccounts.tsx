import { useState } from "react";
import { AlertTriangle, Cloud } from "lucide-react";
import { api } from "../api";
import type { AccountSnapshot, BlazeAccount, Router9Account } from "../types";
import { Badge, Button, Card, Field, Progress, useToast } from "../ui";

const f = (n: number) => Math.round(n).toLocaleString("en-GB");
const when = (ts: number | null | undefined) => (ts ? new Date(ts * 1000).toLocaleString("en-GB") : "unknown");
const ACCESS_LABEL: Record<string, string> = {
  ok: "Confirmed: this account can call the model",
  requires_upgrade: "Not on the Free plan (HTTP 403)",
  not_found: "Model not found for this account (HTTP 404)",
  unknown: "Not confirmed yet",
};
const tone = (t: string): "ok" | "warn" | "err" => (t === "ok" ? "ok" : t === "warn" ? "warn" : "err");

/** Router9 account state as Router9 reports it. Credits are Router9's own unit: never added to Neurons or tokens, and the allowance is shared with Studio and every other key. */
export function Router9Stats({ acc }: { acc: Router9Account }) {
  const c = acc.credits, w = acc.window;
  const usedPct = c.allowance && c.remaining != null ? Math.min(100, ((c.allowance - c.remaining) / c.allowance) * 100) : 0;
  const access = Object.entries(acc.access ?? {});
  return (
    <div className="stack" style={{ gap: 8 }}>
      <div className="row wrap"><Badge tone={tone(acc.tone)} title={acc.blocked_reason}>{acc.status}</Badge>
        <span className="xs faint">Plan: {acc.plan ?? "not verified yet"}{acc.free_plan ? " (free)" : ""}{acc.plan_source === "declared" ? " · declared by you" : acc.verified_at ? ` · checked ${when(acc.verified_at)}` : ""}</span></div>
      {!acc.allowed && <div className="xs" style={{ color: "var(--warn)" }}>No request is sent: {acc.blocked_reason}{acc.wait_s ? ` (retry in about ${Math.ceil(acc.wait_s / 60)} min)` : ""}</div>}
      <div className="ustats">
        <div className="ustat wide"><div className="xs faint">Free credits left (shared account allowance)</div>
          <div className="ustat-v tnum">{c.remaining != null ? `${f(c.remaining)} / ${c.allowance != null ? f(c.allowance) : "?"}` : "Not reported"}</div>
          <div className="xs faint">{c.reset_at ? `renews ${when(c.reset_at)}` : "renewal date not reported"} · the app stops below {f(c.stop_below)} credits</div></div>
        <div className="ustat"><div className="xs faint">4-hour window</div>
          <div className="ustat-v tnum">{w.remaining != null ? `${w.remaining} / ${w.limit}` : `${w.sent_local_4h} sent / ${w.limit}`}</div>
          <div className="xs faint">{w.reset_at ? `resets ${when(w.reset_at)}` : `the app uses at most ${w.safe_limit}`}</div></div>
        <div className="ustat"><div className="xs faint">Prepaid balance</div>
          <div className="ustat-v tnum">{acc.prepaid.balance_credits != null ? f(acc.prepaid.balance_credits) : "Unknown"}</div>
          <div className="xs faint">{acc.prepaid.declared ? "declared by you · " : ""}must stay 0: it is never spent</div></div>
      </div>
      {c.remaining != null && <Progress label="Router9 free credits used" value={usedPct} tone={usedPct >= 90 ? "err" : usedPct >= 75 ? "warn" : ""} />}
      {access.map(([m, a]) => <div key={m} className="xs faint"><span className="mono">{m}</span>: {ACCESS_LABEL[a.status] ?? a.status}{a.at ? ` (${when(a.at)})` : ""}</div>)}
      <div className="xs faint"><AlertTriangle size={12} style={{ verticalAlign: "-2px" }} /> {acc.warning}</div>
    </div>
  );
}

/** BlazeAPI account state: tokens (not credits, not Neurons), the request rate, and what BlazeAPI's own public model list says about each model the app may use. */
export function BlazeStats({ acc }: { acc: BlazeAccount }) {
  const a = acc.allowance, w = acc.window;
  const usedPct = a.limit ? Math.min(100, (a.used / a.limit) * 100) : 0;
  return (
    <div className="stack" style={{ gap: 8 }}>
      <div className="row wrap"><Badge tone={tone(acc.tone)} title={acc.blocked_reason}>{acc.status}</Badge>
        <span className="xs faint">{acc.verified ? `Checked ${when(acc.verified_at)}` : "Not verified yet"}{acc.plan ? ` · plan reported: ${acc.plan}` : ""}</span></div>
      {!acc.allowed && <div className="xs" style={{ color: "var(--warn)" }}>No request is sent: {acc.blocked_reason}{acc.wait_s ? ` (checking again in about ${Math.max(1, Math.ceil(acc.wait_s / 60))} min)` : ""}</div>}
      {acc.billing_alert && <div className="callout err"><AlertTriangle size={16} /><span>A response said it was billed outside the free allowance (billing: {acc.billing_alert.billing ?? "?"}, plan: {acc.billing_alert.plan ?? "?"}). Check your BlazeAPI balance; nothing is sent until you run “Check account”.</span></div>}
      <div className="ustats">
        <div className="ustat wide"><div className="xs faint">{acc.provider === "bazaarlink" ? "Requests sent today (this app's count)" : "Free tokens used today (shared by every free route and key)"}</div>
          <div className="ustat-v tnum">{f(a.used)} / {f(a.limit)}</div>
          <div className="xs faint">{a.source} · the app stops at {f(a.stop_at)} · renews {when(a.reset_at)}</div></div>
        <div className="ustat"><div className="xs faint">Requests / minute</div>
          <div className="ustat-v tnum">{w.sent_last_minute} / {w.limit}</div>
          <div className="xs faint">the app uses at most {w.safe_limit}</div></div>
        <div className="ustat"><div className="xs faint">Tokens sent by this app today</div>
          <div className="ustat-v tnum">{f(a.local_tokens_today)}</div>
          <div className="xs faint">only what the provider reported</div></div>
      </div>
      <Progress label={acc.provider === "bazaarlink" ? "BazaarLink requests today" : "BlazeAPI free tokens used today"} value={usedPct} tone={usedPct >= 90 ? "err" : usedPct >= 75 ? "warn" : ""} />
      {Object.entries(acc.models).map(([m, s]) => (
        <div key={m} className="xs faint"><span className="mono">{m}</span>: {!s.listed ? "not in the provider's model list"
          : `${s.is_free && s.price_in === 0 && s.price_out === 0 ? "listed as free (price 0)" : "NOT listed as free at price 0"} · BlazeAPI status ${s.status ?? "unknown"}${s.unavailable_reason ? ` (${String(s.unavailable_reason).replace(/_/g, " ")})` : ""}`
          + `${s.context_window ? ` · context ${f(s.context_window)}` : ""}${s.zdr === false ? " · no zero-data-retention promise" : ""}`}</div>))}
      {acc.balance != null && <div className="xs faint">Balance reported by BlazeAPI: {acc.balance}. The app never uses a balance: it only calls free routes priced at zero.</div>}
      <div className="xs faint"><AlertTriangle size={12} style={{ verticalAlign: "-2px" }} /> {acc.warning}</div>
    </div>
  );
}

/** What the provider itself says about one model, as a short sentence for the usage table (Router9: access to the Free plan; BlazeAPI: its public model list). */
export function accountModelLine(acc: AccountSnapshot | undefined, model: string): string | null {
  if (!acc) return null;
  if (acc.provider === "router9") {
    const a = acc.access?.[model];
    return a ? ACCESS_LABEL[a.status] ?? a.status : "Access not tested yet";
  }
  const s = acc.models?.[model];
  if (!s) return null;
  if (!s.listed) return "Not in the provider's model list right now";
  const free = s.is_free && s.price_in === 0 && s.price_out === 0 ? "free (price 0)" : "NOT listed as free";
  return `Listed as ${free} · status ${s.status ?? "unknown"}${s.unavailable_reason ? ` (${String(s.unavailable_reason).replace(/_/g, " ")})` : ""}`;
}

export function AccountStats({ acc }: { acc: AccountSnapshot }) {
  return acc.provider !== "router9" ? <BlazeStats acc={acc} /> : <Router9Stats acc={acc} />;
}

/** Router9 only. Router9 refuses to tell an API key the plan and the prepaid balance, so the user states them in writing after reading Studio > Billing.
 *  The declaration sends nothing, is tied to the key, lasts 30 days, and never replaces the access test or any other check of the guard. */
function Router9Declaration({ acc, reload }: { acc: Router9Account; reload: () => void }) {
  const toast = useToast();
  const [phrase, setPhrase] = useState("");
  const [busy, setBusy] = useState(false);
  if (acc.plan_source === "provider") return null;
  const act = async (fn: () => Promise<unknown>, ok: string) => {
    setBusy(true);
    try { await fn(); setPhrase(""); reload(); toast("ok", ok); } catch (e) { toast("err", e instanceof Error ? e.message : "Could not save the declaration"); } finally { setBusy(false); }
  };
  if (acc.declaration) {
    return (
      <div className="callout info" style={{ marginTop: 12 }}>
        <AlertTriangle size={16} />
        <div className="stack" style={{ gap: 6 }}>
          <span><b>Declared by you:</b> plan Free, prepaid balance 0, on {when(acc.declaration.at)}. It is tied to this key and expires on {when(acc.declaration.expires_at)}. If you ever top up the prepaid balance or change plan, withdraw it.</span>
          <div><Button size="sm" busy={busy} onClick={() => act(api.withdrawRouter9, "Declaration withdrawn")}>Withdraw declaration</Button></div>
        </div>
      </div>
    );
  }
  return (
    <div className="callout" style={{ marginTop: 12 }}>
      <AlertTriangle size={16} />
      <div className="stack" style={{ gap: 8, flex: 1 }}>
        <span>{acc.web_only ? "Router9 does not let an API key read the plan or the prepaid balance, so the app cannot check them." : "The app has not been able to read your plan and prepaid balance."} Open Router9 Studio → Billing and look at both. If the plan is <b>Free</b> and the prepaid balance is <b>0</b>, you can declare it here: with a prepaid balance of 0 Router9 refuses (429) instead of charging once the free credits are used up. The declaration alone sends nothing; the access test below is still needed.</span>
        <Field label={`Type exactly: ${acc.confirm_phrase}`}><input className="input" value={phrase} onChange={(e) => setPhrase(e.target.value)} /></Field>
        <div><Button size="sm" variant="primary" busy={busy} disabled={phrase.trim().toUpperCase() !== acc.confirm_phrase} onClick={() => act(() => api.declareRouter9(phrase), "Declaration saved")}>Declare plan Free and prepaid balance 0</Button></div>
      </div>
    </div>
  );
}

/** Settings card: account status plus the two explicit actions. The check only reads; the test sends ONE minimal request. */
export function AccountCard({ acc, reload }: { acc: AccountSnapshot; reload: () => void }) {
  const toast = useToast();
  const blaze = acc.provider !== "router9", bazaar = acc.provider === "bazaarlink";
  const [busy, setBusy] = useState<"check" | "test" | null>(null);
  const [said, setSaid] = useState<string | null>(null);
  const run = async (test: boolean) => {
    setBusy(test ? "test" : "check"); setSaid(null);
    try {
      const r = await api.accountVerify(acc.provider, test);
      const t = r.test;
      setSaid(!test ? (r.account.billing_error ? `Check failed: ${r.account.billing_error.message ?? "unknown error"}` : `Account checked${r.account.plan ? `: plan ${r.account.plan}` : ""}. ${blaze ? "No token" : "No credit"} was used.`)
        : !t ? "No test was run."
        : !t.sent ? `Not sent: ${t.blocked?.reason ?? "blocked by the safety rules"}`
        : t.ok ? `Access confirmed (HTTP ${t.http ?? 200}${t.latency_s != null ? `, ${t.latency_s} s` : ""}${t.in_tokens != null ? `, ${t.in_tokens} in / ${t.out_tokens ?? 0} out tokens` : ""}).`
        : `Not confirmed: ${t.message || (t.http ? `HTTP ${t.http}` : t.error_class) || "failed"}`);
      reload();
    } catch (e) { setSaid(e instanceof Error ? e.message : "Check failed"); toast("err", e instanceof Error ? e.message : "Check failed"); }
    finally { setBusy(null); }
  };
  const canTest = blaze ? acc.verified : acc.verified && acc.free_plan;
  return (
    <Card title={bazaar ? "BazaarLink account (free models)" : blaze ? "BlazeAPI account (MiniMax M2.7)" : "Router9 account (DeepSeek V4 Pro)"} icon={<Cloud size={15} />}>
      <AccountStats acc={acc} />
      {acc.provider === "router9" && <Router9Declaration acc={acc} reload={reload} />}
      <div className="row wrap" style={{ marginTop: 12 }}>
        <Button size="sm" busy={busy === "check"} disabled={busy !== null} onClick={() => run(false)}>{blaze ? "Check account (no tokens)" : "Check account (no credits)"}</Button>
        <Button size="sm" variant="ghost" busy={busy === "test"} disabled={busy !== null || !canTest} onClick={() => run(true)}>{blaze ? "Test access (tiny request)" : "Test access (1 request)"}</Button>
      </div>
      {said && <div className="xs" style={{ marginTop: 8 }} role="status">{said}</div>}
      <div className="xs faint" style={{ marginTop: 8 }}>{blaze
        ? "“Check account” reads BlazeAPI’s model list and your usage and spends no tokens. “Test access” sends one tiny request (at most 64 tokens) from the free allowance. Nothing is sent unless the model is listed as free at a price of zero, available for your account and up, and the daily tokens and the request rate have room. The app never tops up a balance or buys a plan."
        : "“Check account” reads your plan and prepaid balance and uses no credits. “Test access” sends one tiny request and counts as 1 of your 5 free requests per 4 hours. Nothing is sent while the plan is paid, the prepaid balance is above 0, or the free credits are nearly gone; the app never buys credits and never upgrades the plan."}</div>
    </Card>
  );
}
