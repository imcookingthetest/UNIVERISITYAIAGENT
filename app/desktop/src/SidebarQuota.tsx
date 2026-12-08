import { ChevronDown, Gauge } from "lucide-react";
import { api } from "./api";
import type { QuotaSummaryItem } from "./types";
import { Dot, Progress, usePoll } from "./ui";

const n = (v: number) => Math.round(v).toLocaleString("en-GB");
const left = (s: number) => (s >= 3600 ? `${Math.floor(s / 3600)} h ${String(Math.floor((s % 3600) / 60)).padStart(2, "0")} min` : `${Math.max(1, Math.ceil(s / 60))} min`);
const DOT: Record<QuotaSummaryItem["tone"], "ok" | "warn" | "err" | ""> = { ok: "ok", warn: "warn", err: "err", mute: "" };
const RANK = { err: 3, warn: 2, ok: 1, mute: 0 } as const;

function tip(p: QuotaSummaryItem) {
  const amount = p.used != null && p.limit ? `${n(p.used)} of ${n(p.limit)} ${p.unit}` : p.used != null ? `${n(p.used)} ${p.unit}` : null;
  return [p.name, p.note && p.note !== p.detail ? p.note : p.detail, amount && !p.detail.includes(" of ") ? amount : null, p.reset_seconds != null ? `resets in ${left(p.reset_seconds)}` : null].filter(Boolean).join(" · ");
}

/** Quota of every provider, next to the profile. Each provider keeps its own unit (Neurons, requests, credits, tokens): they are never added together.
 *  Everything shown is what the app already recorded or what the provider reported; nothing here sends a request. */
export function SidebarQuota({ collapsed, open, onToggle, onOpenUsage }: { collapsed: boolean; open: boolean; onToggle: () => void; onOpenUsage: () => void }) {
  const q = usePoll(() => api.usageSummary(), 15000, []);
  const rows = (q.data?.providers ?? []).filter((p) => p.enabled || p.tone !== "mute");
  if (!q.data) return null;
  const worst = rows.reduce<QuotaSummaryItem["tone"]>((a, p) => (RANK[p.tone] > RANK[a] ? p.tone : a), "mute");

  if (collapsed) {
    return <button className="nav-item quota-icon" title={rows.map(tip).join("\n")} aria-label="Provider quota: open usage" onClick={onOpenUsage}><Gauge size={18} /><span className={`quota-flag ${worst}`} /></button>;
  }
  return (
    <section className="side-quota" aria-label="Provider quota">
      <button className="side-quota-head" aria-expanded={open} onClick={onToggle}>
        <Gauge size={14} /><span>Quota</span>
        {!open && <span className="side-quota-dots">{rows.map((p) => <Dot key={p.id} tone={DOT[p.tone]} />)}</span>}
        <ChevronDown size={14} className="chev" />
      </button>
      {open && (
        <div className="side-quota-list">
          {rows.map((p) => (
            <button key={p.id} className="q-row" title={tip(p)} onClick={onOpenUsage}>
              <span className="q-top"><Dot tone={DOT[p.tone]} /><span className="q-name">{p.name}</span><span className="q-val tnum">{p.percent != null ? `${Math.round(p.percent)}%` : p.id === "gemini" ? `${p.used ?? 0} req` : "—"}</span></span>
              {p.percent != null && <Progress value={p.percent} tone={p.tone === "err" ? "err" : p.tone === "warn" ? "warn" : ""} label={`${p.name} quota used`} />}
              <span className="q-sub">{p.detail}</span>
            </button>
          ))}
          {rows.length === 0 && <span className="q-sub">No provider is turned on.</span>}
        </div>
      )}
    </section>
  );
}
