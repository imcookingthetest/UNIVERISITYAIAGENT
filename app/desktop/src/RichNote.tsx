import { useEffect, useId, useMemo, useRef, useState, type PointerEvent as RPointerEvent, type ReactNode } from "react";
import { ChevronDown, ChevronRight, Copy, FileSearch, RotateCcw } from "lucide-react";
import { api, imageUrl } from "./api";
import type { Block, DiagramLayout, GraphSeries, RichElement, SessionImage, Segment } from "./types";
import { PhotoResult } from "./PhotoPanel";
import { Badge, Modal, Notes, Button, fmtClock, useToast } from "./ui";

/* Rich notes: renders the typed elements validated by the backend. Nothing here evaluates model-written code: graphs arrive as
   sampled numbers, diagrams as computed positions, formulas as KaTeX (through the same markdown renderer as the rest). */

const PALETTE = ["#7aa7f0", "#ee8a86", "#5fd0a0", "#e6ae4a", "#b69cf0", "#5cc6d9"];

function niceTicks(lo: number, hi: number, n = 5): number[] {
  const span = hi - lo;
  if (!(span > 0)) return [lo];
  const raw = span / n, mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw) ?? raw;
  const out: number[] = [];
  for (let t = Math.ceil(lo / step) * step; t <= hi + 1e-9 * span; t += step) out.push(Number(t.toPrecision(10)));
  return out;
}
const fmt = (v: number) => Number(v.toPrecision(4)).toString();
const clock = (s: number) => fmtClock(Math.max(0, s));

// ---------- source chips ----------
export type SourceHandler = (ref: string) => void;
function Sources({ refs, onSource }: { refs: string[]; onSource: SourceHandler }) {
  return (
    <span className="rn-sources">
      {refs.map((r) => <button key={r} className="rn-chip" onClick={() => onSource(r)} title="Open this source">{r}</button>)}
    </span>
  );
}

// ---------- equation ----------
function Equation({ latex, label, explanation }: { latex: string; label?: string; explanation?: string }) {
  const toast = useToast();
  const [inspect, setInspect] = useState(false);
  const copy = async () => {
    try { await (window.ua?.copyText ? window.ua.copyText(latex) : navigator.clipboard.writeText(latex)); toast("ok", "LaTeX copied"); }
    catch { toast("err", "Could not copy the LaTeX"); }
  };
  return (
    <div className="rn-eq">
      <div className="rn-eq-head">
        {label && <strong className="small">{label}</strong>}
        <span className="spacer" />
        <button className="rn-mini" onClick={() => setInspect((v) => !v)} aria-pressed={inspect} title="Show the LaTeX source"><FileSearch size={13} />Inspect</button>
        <button className="rn-mini" onClick={copy} title="Copy the LaTeX source"><Copy size={13} />Copy LaTeX</button>
      </div>
      <Notes source={`$$\n${latex}\n$$`} />
      {inspect && <pre className="rn-code selectable">{latex}</pre>}
      {explanation && <div className="small muted">{explanation}</div>}
    </div>
  );
}

// ---------- collapsible ----------
function Fold({ title, children, open: initial = true }: { title: string; children: ReactNode; open?: boolean }) {
  const [open, setOpen] = useState(initial);
  return (
    <div className="rn-fold">
      <button className="rn-fold-head" onClick={() => setOpen((v) => !v)} aria-expanded={open}>
        {open ? <ChevronDown size={15} /> : <ChevronRight size={15} />}<span>{title}</span>
      </button>
      {open && <div className="rn-fold-body">{children}</div>}
    </div>
  );
}

// ---------- graph (zoom / pan / hover / series toggle) ----------
const GW = 640, GH = 380, GL = 58, GR = 18, GT = 40, GB = 52;
type View = { x0: number; x1: number; y0: number; y1: number };

export function dataBounds(series: GraphSeries[]): View {
  const xs = series.flatMap((s) => s.points.map((p) => p[0]));
  const ys = series.flatMap((s) => s.points.map((p) => p[1]).filter((v): v is number => v !== null));
  let y0 = Math.min(...ys), y1 = Math.max(...ys);
  if (y1 - y0 < 1e-9) { y0 -= 1; y1 += 1; }
  const pad = (y1 - y0) * 0.06;
  return { x0: Math.min(...xs), x1: Math.max(...xs), y0: y0 - pad, y1: y1 + pad };
}

function GraphView({ g, onSource }: { g: Extract<RichElement, { type: "graph" }>; onSource: SourceHandler }) {
  const home = useMemo(() => dataBounds(g.series), [g]);
  const [view, setView] = useState<View>(home);
  const [hidden, setHidden] = useState<Set<number>>(new Set());
  const [hover, setHover] = useState<number | null>(null);
  const uid = useId().replace(/:/g, "");
  const svg = useRef<SVGSVGElement | null>(null);
  const drag = useRef<{ x: number; y: number; v: View } | null>(null);
  const viewRef = useRef(view);
  viewRef.current = view;
  useEffect(() => setView(home), [home]);

  const px = (x: number) => GL + ((x - view.x0) / (view.x1 - view.x0)) * (GW - GL - GR);
  const py = (y: number) => GH - GB - ((y - view.y0) / (view.y1 - view.y0)) * (GH - GT - GB);
  const toData = (clientX: number, clientY: number) => {
    const r = svg.current!.getBoundingClientRect();
    const sx = ((clientX - r.left) / r.width) * GW, sy = ((clientY - r.top) / r.height) * GH;
    const v = viewRef.current;
    return { x: v.x0 + ((sx - GL) / (GW - GL - GR)) * (v.x1 - v.x0), y: v.y0 + ((GH - GB - sy) / (GH - GT - GB)) * (v.y1 - v.y0), sx, sy };
  };

  useEffect(() => {                       // wheel zoom around the pointer (non-passive so the page does not scroll)
    const el = svg.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const f = e.deltaY < 0 ? 1 / 1.18 : 1.18;
      const c = toData(e.clientX, e.clientY), v = viewRef.current;
      const hs = home.x1 - home.x0, hy = home.y1 - home.y0;
      const nx = Math.min(hs * 8, Math.max(hs * 1e-4, (v.x1 - v.x0) * f)), ny = Math.min(hy * 8, Math.max(hy * 1e-4, (v.y1 - v.y0) * f));
      const kx = (c.x - v.x0) / (v.x1 - v.x0), ky = (c.y - v.y0) / (v.y1 - v.y0);
      setView({ x0: c.x - kx * nx, x1: c.x + (1 - kx) * nx, y0: c.y - ky * ny, y1: c.y + (1 - ky) * ny });
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [home]);

  const visible = g.series.map((s, i) => ({ s, i })).filter(({ i }) => !hidden.has(i));
  const nearest = (s: GraphSeries, x: number) => {
    let best: [number, number] | null = null, bd = Infinity;
    for (const [a, b] of s.points) if (b !== null && Math.abs(a - x) < bd) { bd = Math.abs(a - x); best = [a, b]; }
    return best;
  };
  const onMove = (e: RPointerEvent) => {
    const c = toData(e.clientX, e.clientY);
    if (drag.current) {
      const d = drag.current, r = svg.current!.getBoundingClientRect();
      const dx = ((e.clientX - d.x) / r.width) * GW * ((d.v.x1 - d.v.x0) / (GW - GL - GR));
      const dy = ((e.clientY - d.y) / r.height) * GH * ((d.v.y1 - d.v.y0) / (GH - GT - GB));
      setView({ x0: d.v.x0 - dx, x1: d.v.x1 - dx, y0: d.v.y0 + dy, y1: d.v.y1 + dy });
      return;
    }
    setHover(c.sx >= GL && c.sx <= GW - GR && c.sy >= GT && c.sy <= GH - GB ? c.x : null);
  };
  const tips = hover === null ? [] : visible.map(({ s, i }) => ({ i, s, p: nearest(s, hover) })).filter((t) => t.p);
  const hx = tips.length ? tips[0].p![0] : null;
  const zoomed = view.x0 !== home.x0 || view.x1 !== home.x1 || view.y0 !== home.y0 || view.y1 !== home.y1;

  return (
    <figure className="rn-fig">
      <figcaption className="rn-fig-head">
        <strong>{g.title || "Graph"}</strong>
        <Badge tone={g.basis === "illustrative" ? "warn" : "ok"} title={g.basis === "illustrative" ? "Drawn to explain the idea; it is not data or a plot shown in the lecture." : "Based on a formula or data given in the lecture."}>
          {g.basis === "illustrative" ? "Illustrative – not lecture data" : g.basis === "lecture_formula" ? "From a lecture formula" : "From lecture data"}
        </Badge>
        <span className="spacer" />
        {zoomed && <button className="rn-mini" onClick={() => setView(home)}><RotateCcw size={13} />Reset view</button>}
      </figcaption>
      <svg ref={svg} viewBox={`0 0 ${GW} ${GH}`} className="rn-svg" role="img" aria-label={g.title || "Graph"}
        onPointerDown={(e) => { const c = toData(e.clientX, e.clientY); if (c.sx >= GL) { (e.target as Element).setPointerCapture?.(e.pointerId); drag.current = { x: e.clientX, y: e.clientY, v: view }; } }}
        onPointerUp={() => { drag.current = null; }} onPointerLeave={() => { drag.current = null; setHover(null); }} onPointerMove={onMove}
        onDoubleClick={() => setView(home)} style={{ touchAction: "none", cursor: drag.current ? "grabbing" : "crosshair" }}>
        <title>{g.title || "Graph"}</title>
        <clipPath id={`clip-${uid}`}><rect x={GL} y={GT} width={GW - GL - GR} height={GH - GT - GB} /></clipPath>
        {niceTicks(view.x0, view.x1).map((t) => <g key={`x${t}`}><line x1={px(t)} y1={GT} x2={px(t)} y2={GH - GB} className="rn-grid" /><text x={px(t)} y={GH - GB + 16} textAnchor="middle" className="rn-tick">{fmt(t)}</text></g>)}
        {niceTicks(view.y0, view.y1).map((t) => <g key={`y${t}`}><line x1={GL} y1={py(t)} x2={GW - GR} y2={py(t)} className="rn-grid" /><text x={GL - 6} y={py(t) + 4} textAnchor="end" className="rn-tick">{fmt(t)}</text></g>)}
        <rect x={GL} y={GT} width={GW - GL - GR} height={GH - GT - GB} className="rn-frame" />
        <g clipPath={`url(#clip-${uid})`}>
          {visible.map(({ s, i }) => {
            const col = PALETTE[i % PALETTE.length];
            if (s.style === "scatter") return <g key={i}>{s.points.map(([a, b], k) => b === null ? null : <circle key={k} cx={px(a)} cy={py(b)} r={3} fill={col} />)}</g>;
            let d = "", pen = false;
            for (const [a, b] of s.points) { if (b === null) { pen = false; continue; } d += `${pen ? "L" : "M"}${px(a).toFixed(1)},${py(b).toFixed(1)} `; pen = true; }
            return <path key={i} d={d} fill="none" stroke={col} strokeWidth={2} />;
          })}
          {hx !== null && <line x1={px(hx)} y1={GT} x2={px(hx)} y2={GH - GB} className="rn-cross" />}
          {tips.map((t) => <circle key={t.i} cx={px(t.p![0])} cy={py(t.p![1])} r={4} fill={PALETTE[t.i % PALETTE.length]} stroke="#0b0c0f" />)}
        </g>
        {g.x_label && <text x={(GL + GW - GR) / 2} y={GH - 10} textAnchor="middle" className="rn-axis">{g.x_label}</text>}
        {g.y_label && <text transform={`translate(14 ${(GT + GH - GB) / 2}) rotate(-90)`} textAnchor="middle" className="rn-axis">{g.y_label}</text>}
        {tips.length > 0 && (
          <g transform={`translate(${Math.min(px(hx!) + 10, GW - 150)} ${GT + 6})`} pointerEvents="none">
            <rect width="140" height={14 + 16 * tips.length} rx="6" className="rn-tip" />
            {tips.map((t, k) => <text key={t.i} x="8" y={18 + 16 * k} fill={PALETTE[t.i % PALETTE.length]} className="rn-tiptext">{(t.s.label || `series ${t.i + 1}`).slice(0, 12)}: {fmt(t.p![1])}</text>)}
          </g>
        )}
      </svg>
      <div className="rn-legend">
        {g.series.map((s, i) => (
          <button key={i} className={`rn-chip ${hidden.has(i) ? "off" : ""}`} aria-pressed={!hidden.has(i)}
            onClick={() => setHidden((h) => { const n = new Set(h); n.has(i) ? n.delete(i) : n.add(i); return n; })}>
            <span className="rn-swatch" style={{ background: PALETTE[i % PALETTE.length] }} />{s.label || `series ${i + 1}`}{s.expr ? ` · ${s.expr}` : ""}
          </button>
        ))}
        <span className="xs faint">Scroll to zoom · drag to pan · double-click to reset</span>
      </div>
      {g.caption && <div className="small muted">{g.caption}</div>}
      {g.sources && g.sources.length > 0 && <Sources refs={g.sources} onSource={onSource} />}
    </figure>
  );
}

// ---------- diagram (selection highlights connections) ----------
function DiagramView({ d, onSource }: { d: Extract<RichElement, { type: "diagram" }>; onSource: SourceHandler }) {
  const lay: DiagramLayout = d.layout;
  const [sel, setSel] = useState<string | null>(null);
  const linked = (id: string) => sel === id || lay.edges.some((e) => (e.from === sel && e.to === id) || (e.to === sel && e.from === id));
  const label = (id: string) => lay.nodes.find((n) => n.id === id)?.label ?? id;
  const mid = `arr-${useId().replace(/:/g, "")}`;
  return (
    <figure className="rn-fig">
      <figcaption className="rn-fig-head">
        <strong>{d.title || "Diagram"}</strong>
        <Badge tone={d.basis === "illustrative" ? "warn" : "ok"}>{d.basis === "illustrative" ? "Illustrative diagram" : "From the lecture"}</Badge>
      </figcaption>
      <svg viewBox={`0 0 ${lay.width} ${lay.height}`} className="rn-svg" style={{ maxHeight: 460 }} role="img" aria-label={d.title || "Diagram"} onClick={() => setSel(null)}>
        <title>{d.title || "Diagram"}</title>
        <defs><marker id={mid} markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto"><path d="M0,0 L8,4 L0,8 z" className="rn-arrow" /></marker></defs>
        {lay.edges.map((e, k) => {
          const on = sel === null || e.from === sel || e.to === sel;
          return (
            <g key={k} opacity={on ? 1 : 0.18}>
              <line x1={e.x1} y1={e.y1} x2={e.x2} y2={e.y2} className="rn-edge" markerEnd={`url(#${mid})`} />
              {e.label && <text x={e.lx} y={e.ly} textAnchor="middle" className="rn-edgelabel">{e.label}</text>}
            </g>
          );
        })}
        {lay.nodes.map((n) => (
          <g key={n.id} opacity={sel === null || linked(n.id) ? 1 : 0.3} onClick={(e) => { e.stopPropagation(); setSel(sel === n.id ? null : n.id); }}
            tabIndex={0} role="button" aria-pressed={sel === n.id} aria-label={n.label} onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && setSel(sel === n.id ? null : n.id)} style={{ cursor: "pointer" }}>
            <rect x={n.x} y={n.y} width={n.w} height={n.h} rx={8} className={`rn-node ${sel === n.id ? "sel" : ""}`} />
            {n.lines.map((l, k) => <text key={k} x={n.x + n.w / 2} y={n.y + 22 + 17 * k} textAnchor="middle" className="rn-nodetext">{l}</text>)}
          </g>
        ))}
      </svg>
      <div className="small muted" aria-live="polite">
        {sel ? <>Selected: <strong>{label(sel)}</strong> · {lay.edges.filter((e) => e.to === sel).map((e) => label(e.from)).join(", ") || "no inputs"} → {lay.edges.filter((e) => e.from === sel).map((e) => label(e.to)).join(", ") || "no outputs"}</> : "Click a box to highlight its connections."}
      </div>
      {d.caption && <div className="small muted">{d.caption}</div>}
      {d.sources && d.sources.length > 0 && <Sources refs={d.sources} onSource={onSource} />}
    </figure>
  );
}

// ---------- one element ----------
function Element({ el, onSource, anchor }: { el: RichElement; onSource: SourceHandler; anchor: string }) {
  switch (el.type) {
    case "paragraph": return <Notes source={el.text} />;
    case "heading": return el.level <= 3 ? <h3 id={anchor} className="rn-h">{el.text}</h3> : <h4 id={anchor} className="rn-h">{el.text}</h4>;
    case "definition": return (
      <div className="rn-def"><strong>{el.term}</strong>{el.at !== undefined && <button className="rn-chip" onClick={() => onSource(`t:${clock(el.at!)}`)}>{clock(el.at)}</button>}<Notes source={el.text} /></div>
    );
    case "equation": return <Equation latex={el.latex} label={el.label} explanation={el.explanation} />;
    case "derivation": return (
      <Fold title={el.title || "Derivation"}>{el.steps.map((s, i) => <div key={i}><Equation latex={s.latex} />{s.comment && <div className="small muted" style={{ marginTop: -4 }}>{s.comment}</div>}</div>)}</Fold>
    );
    case "worked_example": return (
      <Fold title={el.title || "Worked example"}>
        <div className="small muted">Problem</div><Notes source={el.problem} />
        <ol className="rn-steps">{el.steps.map((s, i) => <li key={i}><Notes source={s.text} />{s.latex && <Equation latex={s.latex} />}</li>)}</ol>
        {el.result && <div className="rn-result"><strong>Result:</strong> <Notes source={el.result} /></div>}
      </Fold>
    );
    case "graph": return <GraphView g={el} onSource={onSource} />;
    case "diagram": return <DiagramView d={el} onSource={onSource} />;
    case "table": return (
      <div className="rn-table prose selectable">{el.caption && <div className="small muted">{el.caption}</div>}
        <table><thead><tr>{el.columns.map((c, i) => <th key={i}>{c}</th>)}</tr></thead><tbody>{el.rows.map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j}>{c}</td>)}</tr>)}</tbody></table></div>
    );
    case "emphasis": return (
      <div className={`rn-emph ${el.kind}`}>
        <div className="rn-emph-head"><strong>{{ important: "Important", exam: "Exam relevant", warning: "Warning", hint: "Hint" }[el.kind]}</strong>
          {el.attribution === "professor" && el.at !== undefined
            ? <button className="rn-chip" onClick={() => onSource(`t:${clock(el.at!)}`)} title="Open the transcript at this moment">Professor · {clock(el.at)}</button>
            : el.attribution === "slide" ? <span className="xs faint">From a slide</span> : null}
        </div><Notes source={el.text} />
      </div>
    );
    case "quotation": return (
      <blockquote className="rn-quote">“{el.text}”
        <footer>— {el.speaker === "professor" ? "Professor" : el.speaker === "slide" ? "Slide" : "Speaker unknown"} · <button className="rn-chip" onClick={() => onSource(`t:${clock(el.at)}`)}>{clock(el.at)}</button></footer></blockquote>
    );
    case "sources": return <div className="rn-srcrow"><span className="xs faint">Sources</span><Sources refs={el.refs} onSource={onSource} /></div>;
    case "summary": return <div className="rn-summary"><strong>Summary</strong><ul>{el.points.map((p, i) => <li key={i}><Notes source={p} /></li>)}</ul></div>;
    case "uncertainty": return (
      <div className="callout rn-unc"><span><strong>Uncertain.</strong> {el.text}{el.reason ? ` (${el.reason})` : ""}
        {el.at !== undefined && <> <button className="rn-chip" onClick={() => onSource(`t:${clock(el.at!)}`)}>{clock(el.at)}</button></>}</span></div>
    );
  }
}

// ---------- source viewer ----------
function parseT(ref: string): number | null {
  const m = /^t:(?:(\d+):)?(\d{1,2}):(\d{2})$/.exec(ref);
  if (!m) return null;
  return (m[1] ? Number(m[1]) * 3600 : 0) + Number(m[2]) * 60 + Number(m[3]);
}

function SourceModal({ sid, source, onClose }: { sid: string; source: string; onClose: () => void }) {
  const [segs, setSegs] = useState<Segment[] | null>(null);
  const [img, setImg] = useState<SessionImage | null>(null);
  const [err, setErr] = useState("");
  const at = parseT(source);
  const imgId = /^img:(\d+)$/.exec(source)?.[1];
  useEffect(() => {
    if (at !== null) api.transcriptAround(sid, at).then((r) => setSegs(r.segments)).catch(() => setErr("The transcript could not be loaded."));
    else if (imgId) api.images(sid).then((r) => setImg(r.find((i) => i.id === Number(imgId)) ?? null)).catch(() => setErr("The photo could not be loaded."));
  }, [sid, source]);   // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <Modal title={`Source ${source}`} onClose={onClose} actions={<Button variant="primary" onClick={onClose}>Close</Button>}>
      <div className="selectable" style={{ maxHeight: "60vh", overflowY: "auto" }}>
        {err && <div className="small" style={{ color: "var(--err)" }}>{err}</div>}
        {at !== null && (segs === null ? <div className="small muted">Loading…</div> : segs.length === 0
          ? <div className="small muted">No transcript was recorded near {clock(at)}.</div>
          : segs.map((s, i) => <p key={i} className="small" style={{ margin: "0 0 8px", background: s.start_s <= at && at <= s.end_s ? "var(--glass-strong)" : undefined }}><span className="faint tnum">{clock(s.start_s)}</span> {s.text}</p>))}
        {imgId && (img ? <div style={{ display: "grid", gap: 10 }}><img src={imageUrl(img.id, img.added_at)} alt={img.description || "Lecture photo"} style={{ maxWidth: "100%", borderRadius: 8 }} /><div className="xs faint">Photo taken at {fmtClock(img.at_s)}</div><PhotoResult im={img} /></div> : !err && <div className="small muted">Photo {imgId} not found (it may have been removed).</div>)}
        {!at && !imgId && <div className="small muted">Course document reference: {source.slice(4)}. Open the course materials to read it.</div>}
      </div>
    </Modal>
  );
}

// ---------- a whole block ----------
export function BlockBody({ sid, block }: { sid: string; block: Block }) {
  const [src, setSrc] = useState<string | null>(null);
  if (!block.elements) return <Notes source={block.markdown} />;
  return (
    <div className="rn-body">
      {block.elements.map((el, i) => <Element key={i} el={el} onSource={setSrc} anchor={`${block.id}-h${i}`} />)}
      {src && <SourceModal sid={sid} source={src} onClose={() => setSrc(null)} />}
    </div>
  );
}

/** Sub-headings of a block (for the outline). */
export const subHeadings = (b: Block) => (b.elements ?? []).flatMap((e, i) => e.type === "heading" ? [{ id: `${b.id}-h${i}`, text: e.text }] : []);
