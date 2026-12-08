import { createContext, useCallback, useContext, useEffect, useRef, useState, type ButtonHTMLAttributes, type ReactNode } from "react";
import { AlertTriangle, CheckCircle2, Info, X } from "lucide-react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import rehypeKatex from "rehype-katex";
import "katex/dist/katex.min.css";

type BtnProps = ButtonHTMLAttributes<HTMLButtonElement> & { variant?: "primary" | "danger" | "ghost" | "light" | ""; size?: "lg" | "sm" | "icon" | "icon sm" | ""; busy?: boolean };
export function Button({ variant = "", size = "", className = "", busy = false, ...p }: BtnProps) {
  return <button {...p} disabled={p.disabled || busy} aria-busy={busy || undefined} className={`btn ${variant} ${size} ${busy ? "busy" : ""} ${className}`.trim()} />;
}

export function Switch({ checked, onChange, label, disabled }: { checked: boolean; onChange: (v: boolean) => void; label: string; disabled?: boolean }) {
  return <button type="button" role="switch" aria-checked={checked} aria-label={label} disabled={disabled} className="switch" onClick={() => onChange(!checked)} />;
}

export function Segmented<T extends string>({ value, options, onChange, label }: { value: T; options: { id: T; label: ReactNode }[]; onChange: (v: T) => void; label: string }) {
  return (
    <div className="seg" role="group" aria-label={label}>
      {options.map((o) => <button type="button" key={o.id} aria-pressed={value === o.id} onClick={() => onChange(o.id)}>{o.label}</button>)}
    </div>
  );
}

export const Avatar = ({ text, large = false }: { text: string; large?: boolean }) => <div className={`avatar ${large ? "lg" : ""}`} aria-hidden>{text}</div>;
export const Skeleton = ({ h = 16, w = "100%" }: { h?: number; w?: number | string }) => <div className="skeleton" style={{ height: h, width: w }} />;

export function Card({ title, icon, children, className = "", right, ...rest }: {
  title?: string; icon?: ReactNode; children: ReactNode; className?: string; right?: ReactNode; onClick?: () => void; style?: React.CSSProperties;
}) {
  return (
    <section className={`card ${className}`} {...rest}>
      {title && (
        <h3 className="card-title">
          {icon}
          <span>{title}</span>
          <span className="spacer" />
          {right}
        </h3>
      )}
      {children}
    </section>
  );
}

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="field">
      <span className="label">{label}</span>
      {children}
    </label>
  );
}

export function Badge({ tone = "", title, children }: { tone?: "ok" | "warn" | "err" | "info" | "mock" | ""; title?: string; children: ReactNode }) {
  return <span className={`badge ${tone}`} title={title}>{children}</span>;
}

export const Dot = ({ tone = "" }: { tone?: "ok" | "warn" | "err" | "rec" | "work" | "" }) => <span className={`dot ${tone}`} />;

export function Progress({ value, tone = "", label }: { value: number; tone?: "warn" | "err" | ""; label?: string }) {
  return (
    <div className={`progress ${tone}`} role="progressbar" aria-label={label} aria-valuenow={Math.round(value)} aria-valuemin={0} aria-valuemax={100}>
      <div style={{ width: `${Math.max(0, Math.min(100, value))}%` }} />
    </div>
  );
}

export function Empty({ icon, title, children }: { icon: ReactNode; title: string; children?: ReactNode }) {
  return (
    <div className="empty">
      <div className="ico">{icon}</div>
      <strong style={{ color: "var(--text)" }}>{title}</strong>
      <div className="small" style={{ maxWidth: 360 }}>{children}</div>
    </div>
  );
}

const FOCUSABLE = 'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

export function Modal({ title, children, actions, onClose }: { title: string; children: ReactNode; actions: ReactNode; onClose: () => void }) {
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const h = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [onClose]);
  // Focus management for a real modal dialog: move focus in (the first action, normally the cancel one, unless a field already took it),
  // keep Tab inside, and give focus back to what opened the dialog.
  useEffect(() => {
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const el = box.current;
    if (el && !el.contains(document.activeElement)) (el.querySelector<HTMLElement>(".actions " + FOCUSABLE.split(", ").join(", .actions ")) ?? el.querySelector<HTMLElement>(FOCUSABLE) ?? el).focus();
    return () => { if (opener && opener.isConnected) opener.focus(); };
  }, []);
  const trap = (e: React.KeyboardEvent) => {
    if (e.key !== "Tab" || !box.current) return;
    const items = [...box.current.querySelectorAll<HTMLElement>(FOCUSABLE)];
    if (!items.length) { e.preventDefault(); return; }
    const first = items[0], last = items[items.length - 1], now = document.activeElement;
    if (e.shiftKey && (now === first || !box.current.contains(now))) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && (now === last || !box.current.contains(now))) { e.preventDefault(); first.focus(); }
  };
  return (
    <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal" role="dialog" aria-modal="true" aria-label={title} ref={box} tabIndex={-1} onKeyDown={trap}>
        <h3>{title}</h3>
        <div className="modal-body">{children}</div>
        <div className="actions">{actions}</div>
      </div>
    </div>
  );
}

export function Notes({ source }: { source: string }) {
  return (
    <div className="prose selectable">
      <ReactMarkdown remarkPlugins={[remarkGfm, remarkMath]} rehypePlugins={[rehypeKatex]}>{source}</ReactMarkdown>
    </div>
  );
}

// ---------- toasts ----------
type Toast = { id: number; tone: "ok" | "err" | "info"; text: string };
const ToastCtx = createContext<(tone: Toast["tone"], text: string) => void>(() => undefined);
export const useToast = () => useContext(ToastCtx);

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<Toast[]>([]);
  const seq = useRef(0);
  const push = useCallback((tone: Toast["tone"], text: string) => {
    const id = ++seq.current;
    setItems((x) => [...x.slice(-3), { id, tone, text }]);
    setTimeout(() => setItems((x) => x.filter((t) => t.id !== id)), tone === "err" ? 7000 : 3500);
  }, []);
  return (
    <ToastCtx.Provider value={push}>
      {children}
      <div className="toasts" aria-live="polite">
        {items.map((t) => (
          <div className="toast" key={t.id}>
            {t.tone === "ok" ? <CheckCircle2 size={18} color="var(--ok)" /> : t.tone === "err" ? <AlertTriangle size={18} color="var(--err)" /> : <Info size={18} color="var(--info)" />}
            <div className="small" style={{ flex: 1 }}>{t.text}</div>
            <button className="btn ghost icon" style={{ width: 22, height: 22 }} aria-label="Dismiss" onClick={() => setItems((x) => x.filter((i) => i.id !== t.id))}>
              <X size={14} />
            </button>
          </div>
        ))}
      </div>
    </ToastCtx.Provider>
  );
}

// ---------- hooks ----------
export function usePoll<T>(fn: () => Promise<T>, ms: number, deps: unknown[], enabled = true) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const fnRef = useRef(fn);
  fnRef.current = fn;
  const reload = useCallback(async () => {
    try {
      setData(await fnRef.current());
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unknown error");
    }
  }, []);
  useEffect(() => {
    if (!enabled) return;
    let alive = true;
    const tick = () => alive && reload();
    tick();
    const id = setInterval(tick, ms);
    return () => {
      alive = false;
      clearInterval(id);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ms, enabled, reload, ...deps]);
  return { data, error, reload, setData };
}

/** SQLite "YYYY-MM-DD HH:MM:SS" (UTC) or epoch seconds -> Date */
export const toDate = (v: string | number | null | undefined) => v == null || v === "" ? null : typeof v === "number" ? new Date(v * 1000) : new Date(v.replace(" ", "T") + "Z");
export function relTime(v: string | number | null | undefined, now = Date.now()): string {
  const d = toDate(v);
  if (!d || Number.isNaN(d.getTime())) return "";
  const s = Math.round((now - d.getTime()) / 1000);
  if (s < 45) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  if (s < 86400 * 7) return `${Math.round(s / 86400)} d ago`;
  return d.toLocaleDateString("en-GB", { day: "2-digit", month: "short", year: d.getFullYear() === new Date(now).getFullYear() ? undefined : "numeric" });
}
export const fmtDur = (s: number) => { const m = Math.round(s / 60); return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, "0")} min`; };

export const fmtClock = (s: number) => {
  const t = Math.max(0, Math.floor(s));
  return `${String(Math.floor(t / 3600)).padStart(2, "0")}:${String(Math.floor((t % 3600) / 60)).padStart(2, "0")}:${String(t % 60).padStart(2, "0")}`;
};
export const fmtDate = (iso: string | null) =>
  iso ? new Date(iso.replace(" ", "T") + "Z").toLocaleString("en-GB", { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" }) : "";

