import { useState } from "react";
import { ArrowDown, ArrowUp, Plus, Trash2 } from "lucide-react";
import type { RichElement } from "./types";
import { Notes } from "./ui";

// Structured editor: every element keeps its type; each type has its own fields. Nothing is converted to plain text.
// The backend re-validates everything (all-or-nothing) and recalculates sampled graph points and diagram layout.
/* eslint-disable @typescript-eslint/no-explicit-any */
type El = any;
type Props = { elements: RichElement[]; errors: Record<number, string>; onChange: (els: RichElement[]) => void };

export const TYPE_LABEL: Record<string, string> = {
  paragraph: "Paragraph", heading: "Heading", definition: "Definition", equation: "Equation", derivation: "Derivation",
  worked_example: "Worked example", graph: "Graph", diagram: "Diagram", table: "Table", emphasis: "Emphasis",
  quotation: "Professor quote", sources: "Source references", summary: "Summary", uncertainty: "Uncertainty",
};

const TEMPLATES: Record<string, El> = {
  paragraph: { type: "paragraph", text: "New paragraph" }, heading: { type: "heading", text: "New heading", level: 3 },
  definition: { type: "definition", term: "Term", text: "Definition" }, equation: { type: "equation", latex: "x=1" },
  derivation: { type: "derivation", steps: [{ latex: "a=b" }] }, worked_example: { type: "worked_example", problem: "Problem", steps: [{ text: "Step" }] },
  graph: { type: "graph", x_min: -10, x_max: 10, series: [{ label: "y", kind: "expression", expr: "x^2" }], basis: "illustrative" },
  diagram: { type: "diagram", nodes: [{ id: "a", label: "A" }, { id: "b", label: "B" }], edges: [{ from: "a", to: "b" }], basis: "illustrative" },
  table: { type: "table", columns: ["A", "B"], rows: [["", ""]] }, emphasis: { type: "emphasis", text: "Important", kind: "important", attribution: "assistant" },
  quotation: { type: "quotation", text: "Quote", speaker: "professor", at: "" }, sources: { type: "sources", refs: ["t:00:00"] },
  summary: { type: "summary", points: ["Point"] }, uncertainty: { type: "uncertainty", text: "Unclear" },
};

const mmss = (v: unknown) => {
  if (typeof v !== "number") return typeof v === "string" ? v : "";
  const s = Math.floor(v);
  return s >= 3600 ? `${Math.floor(s / 3600)}:${String(Math.floor((s % 3600) / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}` : `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
};
const num = (v: string) => (v.trim() === "" || !Number.isFinite(Number(v)) ? undefined : Number(v));

function F({ label, children, wide }: { label: string; children: React.ReactNode; wide?: boolean }) {
  return <label className={`ee-field ${wide ? "wide" : ""}`}><span className="label">{label}</span>{children}</label>;
}
const Txt = ({ v, on, ph, mono }: { v?: string; on: (s: string) => void; ph?: string; mono?: boolean }) =>
  <input className={`input ${mono ? "mono" : ""}`} value={v ?? ""} placeholder={ph} spellCheck={false} onChange={(e) => on(e.target.value)} />;
const Area = ({ v, on, rows = 3, mono }: { v?: string; on: (s: string) => void; rows?: number; mono?: boolean }) =>
  <textarea className={`textarea ${mono ? "mono" : ""}`} rows={rows} value={v ?? ""} spellCheck={false} onChange={(e) => on(e.target.value)} />;
const Pick = ({ v, on, opts }: { v: string; on: (s: string) => void; opts: string[] }) =>
  <select className="select" value={v} onChange={(e) => on(e.target.value)}>{opts.map((o) => <option key={o}>{o}</option>)}</select>;
const Mini = ({ onClick, label, children }: { onClick: () => void; label: string; children: React.ReactNode }) =>
  <button type="button" className="btn ghost icon ee-mini" aria-label={label} title={label} onClick={onClick}>{children}</button>;

// comma-separated list (sources) and "x, y" lines (graph points) keep their own text while typing
function Csv({ v, on }: { v?: string[]; on: (a: string[]) => void }) {
  const [t, setT] = useState((v ?? []).join(", "));
  return <input className="input mono" value={t} spellCheck={false} placeholder="t:03:10, img:2, doc:1/slide 4"
    onChange={(e) => { setT(e.target.value); on(e.target.value.split(",").map((s) => s.trim()).filter(Boolean)); }} />;
}
function Points({ v, on }: { v: [number, number | null][]; on: (p: [number, number | null][]) => void }) {
  const [t, setT] = useState(v.map((p) => `${p[0]}, ${p[1] ?? ""}`).join("\n"));
  return <textarea className="textarea mono" rows={5} value={t} spellCheck={false} placeholder={"x, y (one point per line)"}
    onChange={(e) => {
      setT(e.target.value);
      on(e.target.value.split("\n").map((l) => l.split(/[,;\s]+/).filter(Boolean)).filter((p) => p.length >= 1 && Number.isFinite(Number(p[0])))
        .map((p) => [Number(p[0]), p[1] !== undefined && Number.isFinite(Number(p[1])) ? Number(p[1]) : null] as [number, number | null]));
    }} />;
}

function List<T>({ items, set, make, render, add, min = 1 }: { items: T[]; set: (a: T[]) => void; make: () => T; render: (it: T, i: number, up: (n: T) => void) => React.ReactNode; add: string; min?: number }) {
  const up = (i: number) => (n: T) => set(items.map((x, j) => (j === i ? n : x)));
  return (
    <div className="ee-list">
      {items.map((it, i) => (
        <div className="ee-item" key={i}>
          <div className="ee-item-body">{render(it, i, up(i))}</div>
          {items.length > min && <Mini label="Remove" onClick={() => set(items.filter((_, j) => j !== i))}><Trash2 size={14} /></Mini>}
        </div>
      ))}
      <button type="button" className="btn ghost sm ee-add" onClick={() => set([...items, make()])}><Plus size={13} />{add}</button>
    </div>
  );
}

function Body({ el, set }: { el: El; set: (e: El) => void }) {
  const p = (k: string) => (v: unknown) => set({ ...el, [k]: v });
  switch (el.type) {
    case "paragraph": return <F label="Text (Markdown and $LaTeX$)" wide><Area v={el.text} on={p("text")} rows={4} /></F>;
    case "heading": return <div className="ee-grid"><F label="Heading" wide><Txt v={el.text} on={p("text")} /></F><F label="Level"><Pick v={String(el.level ?? 3)} on={(s) => p("level")(Number(s))} opts={["2", "3", "4"]} /></F></div>;
    case "definition": return <div className="ee-grid"><F label="Term"><Txt v={el.term} on={p("term")} /></F><F label="At (mm:ss)"><Txt v={mmss(el.at)} on={p("at")} ph="optional" /></F><F label="Definition" wide><Area v={el.text} on={p("text")} /></F></div>;
    case "equation": return (
      <div className="ee-grid">
        <F label="LaTeX" wide><Area v={el.latex} on={p("latex")} rows={2} mono /></F>
        <div className="ee-preview wide"><Notes source={`$$${el.latex || ""}$$`} /></div>
        <F label="Label"><Txt v={el.label} on={p("label")} ph="e.g. Boltzmann" /></F>
        <F label="Explanation"><Txt v={el.explanation} on={p("explanation")} /></F>
      </div>);
    case "derivation": return (
      <div className="ee-grid"><F label="Title" wide><Txt v={el.title} on={p("title")} ph="optional" /></F>
        <div className="wide"><span className="label">Steps</span>
          <List items={el.steps} set={p("steps")} make={() => ({ latex: "a=b" })} add="Add step"
            render={(s: El, _i, up) => <div className="ee-grid"><F label="LaTeX" wide><Area v={s.latex} on={(v) => up({ ...s, latex: v })} rows={2} mono /></F><F label="Comment" wide><Txt v={s.comment} on={(v) => up({ ...s, comment: v })} ph="why this step" /></F></div>} /></div></div>);
    case "worked_example": return (
      <div className="ee-grid"><F label="Title"><Txt v={el.title} on={p("title")} /></F><F label="Result"><Txt v={el.result} on={p("result")} /></F>
        <F label="Problem" wide><Area v={el.problem} on={p("problem")} /></F>
        <div className="wide"><span className="label">Calculation steps</span>
          <List items={el.steps} set={p("steps")} make={() => ({ text: "Step" })} add="Add step"
            render={(s: El, _i, up) => <div className="ee-grid"><F label="Step" wide><Txt v={s.text} on={(v) => up({ ...s, text: v })} /></F><F label="LaTeX" wide><Txt v={s.latex} on={(v) => up({ ...s, latex: v })} mono ph="optional" /></F></div>} /></div></div>);
    case "graph": return (
      <div className="ee-grid">
        <F label="Title"><Txt v={el.title} on={p("title")} /></F><F label="Caption"><Txt v={el.caption} on={p("caption")} /></F>
        <F label="X label"><Txt v={el.x_label} on={p("x_label")} /></F><F label="Y label"><Txt v={el.y_label} on={p("y_label")} /></F>
        <F label="X min"><input className="input" type="number" value={el.x_min ?? ""} onChange={(e) => p("x_min")(num(e.target.value))} /></F>
        <F label="X max"><input className="input" type="number" value={el.x_max ?? ""} onChange={(e) => p("x_max")(num(e.target.value))} /></F>
        <F label="Basis"><Pick v={el.basis ?? "illustrative"} on={p("basis")} opts={["illustrative", "lecture_data", "lecture_formula"]} /></F>
        <F label="Sources"><Csv v={el.sources} on={p("sources")} /></F>
        <div className="wide"><span className="label">Series</span>
          <List items={el.series} set={p("series")} make={() => ({ label: "y", kind: "expression", expr: "x" })} add="Add series"
            render={(s: El, _i, up) => (
              <div className="ee-grid">
                <F label="Label"><Txt v={s.label} on={(v) => up({ ...s, label: v })} /></F>
                <F label="Type"><Pick v={s.kind} on={(v) => up({ ...s, kind: v, ...(v === "expression" ? { expr: s.expr || "x" } : { points: s.points?.length >= 2 ? s.points : [[0, 0], [1, 1]] }) })} opts={["expression", "points"]} /></F>
                {s.kind === "expression" ? <F label="y(x) = (recalculated on save)" wide><Txt v={s.expr} on={(v) => up({ ...s, expr: v })} mono /></F>
                  : <><F label="Style"><Pick v={s.style ?? "line"} on={(v) => up({ ...s, style: v })} opts={["line", "scatter"]} /></F><F label="Data points" wide><Points v={s.points ?? []} on={(v) => up({ ...s, points: v })} /></F></>}
              </div>)} /></div>
      </div>);
    case "diagram": {
      const ids: string[] = el.nodes.map((n: El) => n.id);
      const nextId = () => { let k = el.nodes.length + 1; while (ids.includes(`n${k}`)) k++; return `n${k}`; };
      return (
        <div className="ee-grid">
          <F label="Title"><Txt v={el.title} on={p("title")} /></F><F label="Direction"><Pick v={el.direction ?? "TB"} on={p("direction")} opts={["TB", "LR"]} /></F>
          <F label="Basis"><Pick v={el.basis ?? "illustrative"} on={p("basis")} opts={["illustrative", "lecture"]} /></F><F label="Sources"><Csv v={el.sources} on={p("sources")} /></F>
          <F label="Caption" wide><Txt v={el.caption} on={p("caption")} /></F>
          <div className="wide"><span className="label">Nodes</span>
            <List items={el.nodes} set={(nodes: El[]) => set({ ...el, nodes, edges: el.edges.filter((e: El) => nodes.some((n) => n.id === e.from) && nodes.some((n) => n.id === e.to)) })}
              make={() => ({ id: nextId(), label: "Node" })} add="Add node"
              render={(n: El, _i, up) => <div className="ee-grid"><F label={`Label (id ${n.id})`}><Txt v={n.label} on={(v) => up({ ...n, label: v })} /></F><F label="Group"><Txt v={n.group} on={(v) => up({ ...n, group: v })} ph="optional" /></F></div>} /></div>
          <div className="wide"><span className="label">Relationships</span>
            <List items={el.edges} min={0} set={p("edges")} make={() => ({ from: ids[0], to: ids[ids.length - 1] })} add="Add relationship"
              render={(e: El, _i, up) => <div className="ee-grid three"><F label="From"><Pick v={e.from} on={(v) => up({ ...e, from: v })} opts={ids} /></F><F label="To"><Pick v={e.to} on={(v) => up({ ...e, to: v })} opts={ids} /></F><F label="Label"><Txt v={e.label} on={(v) => up({ ...e, label: v })} ph="optional" /></F></div>} /></div>
        </div>);
    }
    case "table": return (
      <div className="ee-grid"><F label="Caption" wide><Txt v={el.caption} on={p("caption")} /></F>
        <div className="wide ee-table">
          <div className="ee-trow">{el.columns.map((c: string, ci: number) => <input key={ci} className="input ee-th" value={c} aria-label={`Column ${ci + 1}`} onChange={(e) => p("columns")(el.columns.map((x: string, j: number) => (j === ci ? e.target.value : x)))} />)}
            {el.columns.length < 8 && <Mini label="Add column" onClick={() => set({ ...el, columns: [...el.columns, "New"], rows: el.rows.map((r: string[]) => [...r, ""]) })}><Plus size={14} /></Mini>}
            {el.columns.length > 1 && <Mini label="Remove last column" onClick={() => set({ ...el, columns: el.columns.slice(0, -1), rows: el.rows.map((r: string[]) => r.slice(0, -1)) })}><Trash2 size={14} /></Mini>}</div>
          {el.rows.map((r: string[], ri: number) => (
            <div className="ee-trow" key={ri}>{el.columns.map((_: string, ci: number) => <input key={ci} className="input" value={r[ci] ?? ""} aria-label={`Row ${ri + 1}, column ${ci + 1}`}
              onChange={(e) => p("rows")(el.rows.map((x: string[], j: number) => (j === ri ? el.columns.map((_c: string, k: number) => (k === ci ? e.target.value : x[k] ?? "")) : x)))} />)}
              {el.rows.length > 1 && <Mini label="Remove row" onClick={() => p("rows")(el.rows.filter((_: string[], j: number) => j !== ri))}><Trash2 size={14} /></Mini>}</div>))}
          <button type="button" className="btn ghost sm ee-add" onClick={() => p("rows")([...el.rows, el.columns.map(() => "")])}><Plus size={13} />Add row</button>
        </div></div>);
    case "emphasis": return (
      <div className="ee-grid three"><F label="Kind"><Pick v={el.kind} on={p("kind")} opts={["important", "exam", "warning", "hint"]} /></F><F label="Attribution"><Pick v={el.attribution} on={p("attribution")} opts={["professor", "slide", "assistant"]} /></F><F label="At (mm:ss)"><Txt v={mmss(el.at)} on={p("at")} ph={el.attribution === "professor" ? "required" : "optional"} /></F>
        <F label="Text" wide><Area v={el.text} on={p("text")} /></F></div>);
    case "quotation": return (
      <div className="ee-grid"><F label="Speaker"><Pick v={el.speaker} on={p("speaker")} opts={["professor", "slide", "unknown"]} /></F><F label="At (mm:ss, required)"><Txt v={mmss(el.at)} on={p("at")} /></F>
        <F label="Quotation (exact words)" wide><Area v={el.text} on={p("text")} /></F>
        <div className="xs faint wide">Your own quotations are not checked against the transcript; only keep exact words.</div></div>);
    case "sources": return <F label="References (t:MM:SS, img:N, doc:N/part)" wide><Csv v={el.refs} on={p("refs")} /></F>;
    case "summary": return <List items={el.points} set={p("points")} make={() => "Point"} add="Add point" render={(s: string, _i, up) => <Txt v={s} on={up} />} />;
    case "uncertainty": return <div className="ee-grid"><F label="At (mm:ss)"><Txt v={mmss(el.at)} on={p("at")} ph="optional" /></F><F label="Reason"><Txt v={el.reason} on={p("reason")} /></F><F label="What is unclear" wide><Area v={el.text} on={p("text")} /></F></div>;
    default: return <div className="callout"><span>Unknown element type "{String(el.type)}". It is kept unchanged and cannot be edited here.</span></div>;
  }
}

export function ElementsEditor({ elements, errors, onChange }: Props) {
  const els = elements as El[];
  const [kind, setKind] = useState("paragraph");
  const move = (i: number, d: number) => { const a = [...els]; [a[i], a[i + d]] = [a[i + d], a[i]]; onChange(a); };
  return (
    <div className="ee">
      {els.map((el, i) => (
        <div className={`ee-el ${errors[i] ? "bad" : ""}`} key={i}>
          <div className="ee-head">
            <span className="ee-type">{TYPE_LABEL[el.type] ?? el.type}</span><span className="spacer" />
            <Mini label="Move up" onClick={() => move(i, -1)}><ArrowUp size={14} /></Mini>
            <Mini label="Move down" onClick={() => move(i, 1)}><ArrowDown size={14} /></Mini>
            <Mini label="Delete element" onClick={() => onChange(els.filter((_, j) => j !== i))}><Trash2 size={14} /></Mini>
          </div>
          <Body el={el} set={(n) => onChange(els.map((x, j) => (j === i ? n : x)))} />
          {errors[i] && <div className="ee-err" role="alert">{errors[i]}</div>}
        </div>
      ))}
      <div className="ee-addbar">
        <select className="select" value={kind} onChange={(e) => setKind(e.target.value)} aria-label="Element type">{Object.keys(TEMPLATES).map((k) => <option key={k} value={k}>{TYPE_LABEL[k]}</option>)}</select>
        <button type="button" className="btn sm" onClick={() => onChange([...els, structuredClone(TEMPLATES[kind])])}><Plus size={14} />Add element</button>
      </div>
    </div>
  );
}
