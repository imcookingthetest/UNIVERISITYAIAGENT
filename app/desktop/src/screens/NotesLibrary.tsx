import { useMemo, useState } from "react";
import { Download, NotebookText, Pencil, Search, Shapes } from "lucide-react";
import { api } from "../api";
import type { NoteLibraryItem } from "../types";
import type { Go } from "../routes";
import { Badge, Button, Card, Empty, Segmented, Skeleton, fmtDur, relTime, usePoll, useToast } from "../ui";
import { STATE_TONE } from "./Home";

export function NotesLibrary({ go }: { go: Go }) {
  const toast = useToast();
  const lib = usePoll(api.notesLibrary, 6000, []);
  const [q, setQ] = useState("");
  const [course, setCourse] = useState<string>("all");
  const [sort, setSort] = useState<"recent" | "title">("recent");
  const [busy, setBusy] = useState<string | null>(null);
  const courses = useMemo(() => Array.from(new Set((lib.data ?? []).map((n) => n.course ?? "No course"))).sort(), [lib.data]);
  const list = useMemo(() => {
    const t = q.trim().toLowerCase();
    return (lib.data ?? [])
      .filter((n) => (course === "all" || (n.course ?? "No course") === course) && (!t || [n.title, n.course ?? "", n.preview, ...n.headings].join(" ").toLowerCase().includes(t)))
      .sort((a, b) => sort === "title" ? (a.title || "").localeCompare(b.title || "") : (b.updated_at ?? "").localeCompare(a.updated_at ?? ""));
  }, [lib.data, q, course, sort]);

  const exportNote = async (n: NoteLibraryItem) => {
    if (!window.ua) return;
    setBusy(n.id);
    try {
      const { markdown, assets, binary_assets } = await api.exportBundle(n.id);
      const name = (n.title || "lecture-notes").replace(/[^\w\- ]+/g, "").trim().replace(/\s+/g, "-") || "lecture-notes";
      const p = await window.ua.saveMarkdown(name, markdown, assets, binary_assets);
      if (p) toast("ok", `Saved ${p}`);
    } catch (e) { toast("err", e instanceof Error ? e.message : "Export failed"); }
    setBusy(null);
  };

  return (
    <div className="page">
      <div className="page-inner">
        <div className="page-head"><div><h1 className="page-title">My Notes</h1><p className="page-sub">Every lesson’s notes in one place. Open one to read, edit or export it.</p></div></div>
        <div className="toolbar">
          <div className="search" style={{ flex: "1 1 280px", maxWidth: 420 }}><Search size={16} /><input className="input" placeholder="Search titles, sections and text" aria-label="Search notes" value={q} onChange={(e) => setQ(e.target.value)} /></div>
          {courses.length > 1 && <select className="select" aria-label="Filter by course" value={course} onChange={(e) => setCourse(e.target.value)} style={{ width: 220 }}><option value="all">All courses</option>{courses.map((c) => <option key={c} value={c}>{c}</option>)}</select>}
          <span className="spacer" />
          <Segmented label="Sort" value={sort} onChange={setSort} options={[{ id: "recent", label: "Recently edited" }, { id: "title", label: "Title" }]} />
        </div>
        {!lib.data ? <div className="stack">{[0, 1, 2].map((i) => <div key={i} className="card"><Skeleton h={22} w="40%" /><div style={{ height: 10 }} /><Skeleton h={14} /></div>)}</div>
          : lib.data.length === 0 ? <Card><Empty icon={<NotebookText size={22} />} title="No notes yet">Notes appear here a few minutes into your first lesson, and stay after it ends.<div style={{ marginTop: 12 }}><Button variant="primary" onClick={() => go({ name: "courses", courseId: null })}>Go to courses</Button></div></Empty></Card>
            : list.length === 0 ? <Card><Empty icon={<Search size={22} />} title="Nothing matches">Try a different search or course.</Empty></Card>
              : (
                <div className="stack stagger">
                  {list.map((n, i) => (
                    <Card key={n.id} className="interactive note-card" style={{ ["--i" as string]: Math.min(i, 8) }} onClick={() => go({ name: "notes", sid: n.id, from: { name: "library" } })}>
                      <div className="row" style={{ alignItems: "flex-start" }}>
                        <div style={{ minWidth: 0, flex: 1 }}>
                          <div className="nc-title">{n.title || "Untitled lesson"}</div>
                          <div className="small muted">{n.course ?? "No course"} · edited {relTime(n.updated_at)} · {fmtDur(n.recorded_seconds)} lesson</div>
                        </div>
                        <Badge tone={STATE_TONE[n.state]}>{n.state}</Badge>
                      </div>
                      {n.preview && <p className="nc-preview">{n.preview}</p>}
                      <div className="row wrap" style={{ gap: 6 }}>
                        {n.headings.map((h) => <span className="chip static" key={h}>{h.length > 34 ? `${h.slice(0, 33)}…` : h}</span>)}
                        {n.blocks > n.headings.length && <span className="xs faint">+{n.blocks - n.headings.length} more</span>}
                        <span className="spacer" />
                        {n.rich > 0 && <Badge tone="info" title="Sections with formulas, graphs, diagrams or tables"><Shapes size={12} />{n.rich} rich</Badge>}
                        {n.edited > 0 && <Badge title="Sections you edited are never overwritten by the AI"><Pencil size={12} />{n.edited} edited</Badge>}
                        <Badge tone={n.exported_at ? "ok" : ""} title={n.exported_at ? new Date(n.exported_at * 1000).toLocaleString("en-GB") : "No exported copy was written for this lesson"}>{n.exported_at ? `Exported ${relTime(n.exported_at)}` : "Not exported"}</Badge>
                        <Button size="sm" busy={busy === n.id} onClick={(e) => { e.stopPropagation(); exportNote(n); }}><Download size={13} />Export</Button>
                      </div>
                    </Card>
                  ))}
                </div>
              )}
      </div>
    </div>
  );
}
