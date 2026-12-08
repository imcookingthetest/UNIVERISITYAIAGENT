import { useMemo, useState } from "react";
import { ArrowLeft, BookOpen, Eye, FileText, FileUp, Image as ImageIcon, Mic, Pencil, Plus, Presentation, Search, Trash2 } from "lucide-react";
import { api } from "../api";
import type { Course, Lesson, Material } from "../types";
import type { Go } from "../routes";
import { Badge, Button, Card, Empty, Field, Modal, Segmented, Skeleton, fmtClock, fmtDur, relTime, toDate, useToast, usePoll } from "../ui";
import { CourseMark, NewCourseModal } from "../courseUi";
import { STATE_TONE, Timeline } from "./Home";

const KIND_ICON = { pdf: FileText, pptx: Presentation, image: ImageIcon } as const;
type Sort = "recent" | "name";
type Filter = "all" | "lessons" | "empty";

export function Courses({ selected, go, recordingCourseId, onResume }: { selected: number | null; go: Go; recordingCourseId: number | null; onResume: () => void }) {
  const toast = useToast();
  const courses = usePoll(api.courses, 4000, []);
  const [q, setQ] = useState("");
  const [sort, setSort] = useState<Sort>("recent");
  const [filter, setFilter] = useState<Filter>("all");
  const [modal, setModal] = useState<null | { mode: "new" } | { mode: "rename"; course: Course }>(null);
  const [name, setName] = useState("");
  const course = courses.data?.find((c) => c.id === selected) ?? null;

  const list = useMemo(() => {
    const t = q.trim().toLowerCase();
    return (courses.data ?? [])
      .filter((c) => (!t || c.name.toLowerCase().includes(t)) && (filter === "all" || (filter === "lessons" ? c.lessons > 0 : c.lessons === 0)))
      .sort((a, b) => sort === "name" ? a.name.localeCompare(b.name) : (b.last_lesson ?? b.created_at).localeCompare(a.last_lesson ?? a.created_at));
  }, [courses.data, q, sort, filter]);

  const rename = async () => {
    if (modal?.mode !== "rename") return;
    try { await api.renameCourse(modal.course.id, name); setModal(null); courses.reload(); }
    catch (e) { toast("err", e instanceof Error ? e.message : "Could not rename the course"); }
  };
  const remove = async (c: Course) => {
    try { await api.deleteCourse(c.id); go({ name: "courses", courseId: null }); courses.reload(); }
    catch (e) { toast("err", e instanceof Error ? e.message : "Could not delete the course"); }
  };

  if (selected !== null && !courses.data) return <div className="page"><div className="page-inner"><Skeleton h={60} w={320} /></div></div>;
  if (selected !== null && !course) return <div className="page"><div className="page-inner"><Empty icon={<BookOpen size={20} />} title="Course not found"><Button onClick={() => go({ name: "courses", courseId: null })}>Back to courses</Button></Empty></div></div>;

  return (
    <div className="page">
      <div className="page-inner">
        {course ? (
          <CourseDetail course={course} go={go} locked={recordingCourseId !== null} recording={recordingCourseId === course.id} onResume={onResume} changed={courses.reload}
            onRename={() => { setName(course.name); setModal({ mode: "rename", course }); }} onDelete={() => remove(course)} />
        ) : (
          <>
            <div className="page-head">
              <div><h1 className="page-title">Courses</h1><p className="page-sub">Each course keeps its materials, lessons and notes together.</p></div>
              <Button variant="primary" onClick={() => setModal({ mode: "new" })}><Plus size={16} />New course</Button>
            </div>
            {recordingCourseId !== null && (
              <div className="callout info" style={{ marginBottom: "var(--s-4)", alignItems: "center" }}><span className="dot rec" /><span>A lesson is being recorded.</span><span className="spacer" /><Button size="sm" onClick={onResume}>Return to lesson</Button></div>
            )}
            <div className="toolbar">
              <div className="search" style={{ flex: "1 1 260px", maxWidth: 380 }}><Search size={16} /><input className="input" placeholder="Search courses" aria-label="Search courses" value={q} onChange={(e) => setQ(e.target.value)} /></div>
              <Segmented label="Filter" value={filter} onChange={setFilter} options={[{ id: "all", label: "All" }, { id: "lessons", label: "With lessons" }, { id: "empty", label: "No lessons yet" }]} />
              <span className="spacer" />
              <Segmented label="Sort" value={sort} onChange={setSort} options={[{ id: "recent", label: "Recent" }, { id: "name", label: "Name" }]} />
            </div>
            {!courses.data ? (
              <div className="grid cols-3">{[0, 1, 2].map((i) => <div key={i} className="card"><Skeleton h={40} w={40} /><div style={{ height: 14 }} /><Skeleton h={20} w="70%" /><div style={{ height: 8 }} /><Skeleton h={14} w="50%" /></div>)}</div>
            ) : courses.data.length === 0 ? (
              <Card><Empty icon={<BookOpen size={22} />} title="No courses yet">Create your first course, then import its slides and start recording.<div style={{ marginTop: 12 }}><Button variant="primary" onClick={() => setModal({ mode: "new" })}><Plus size={16} />New course</Button></div></Empty></Card>
            ) : list.length === 0 ? (
              <Card><Empty icon={<Search size={22} />} title="No course matches">Try another search or filter.</Empty></Card>
            ) : (
              <div className="grid cols-3 stagger">
                {list.map((c, i) => (
                  <Card key={c.id} className="interactive course-card" style={{ ["--i" as string]: Math.min(i, 9) }} onClick={() => go({ name: "courses", courseId: c.id })}>
                    <div className="row"><CourseMark /><span className="spacer" />{recordingCourseId === c.id && <Badge tone="err">● recording</Badge>}</div>
                    <div className="cc-name">{c.name}</div>
                    <div className="small muted">{c.lessons} {c.lessons === 1 ? "lesson" : "lessons"} · {c.materials} {c.materials === 1 ? "file" : "files"}</div>
                    <div className="cc-foot xs faint"><span>{c.last_lesson ? `Last lesson ${relTime(c.last_lesson)}` : "No lessons yet"}</span>{c.last_notes && <span>Notes updated {relTime(c.last_notes)}</span>}</div>
                  </Card>
                ))}
              </div>
            )}
          </>
        )}
      </div>
      {modal?.mode === "new" && <NewCourseModal onClose={() => setModal(null)} onCreated={(id) => { courses.reload(); go({ name: "courses", courseId: id }); }} />}
      {modal?.mode === "rename" && (
        <Modal title="Rename course" onClose={() => setModal(null)} actions={<><Button variant="ghost" onClick={() => setModal(null)}>Cancel</Button><Button variant="primary" disabled={!name.trim()} onClick={rename}>Save</Button></>}>
          <Field label="Course name"><input className="input" autoFocus value={name} onChange={(e) => setName(e.target.value)} onKeyDown={(e) => e.key === "Enter" && name.trim() && rename()} /></Field>
        </Modal>
      )}
    </div>
  );
}

type Tab = "overview" | "lessons" | "materials";

function CourseDetail({ course, go, locked, recording, onResume, changed, onRename, onDelete }: {
  course: Course; go: Go; locked: boolean; recording: boolean; onResume: () => void; changed: () => void; onRename: () => void; onDelete: () => void;
}) {
  const toast = useToast();
  const [tab, setTab] = useState<Tab>("overview");
  const materials = usePoll(() => api.materials(course.id), 4000, [course.id]);
  const lessons = usePoll(() => api.lessons(course.id), 4000, [course.id]);
  const activity = usePoll(() => api.activity(120), 8000, []);
  const [over, setOver] = useState(false);
  const [busy, setBusy] = useState(false);
  const [preview, setPreview] = useState<number | null>(null);
  const total = (lessons.data ?? []).reduce((n, l) => n + l.recorded_seconds, 0);
  const mine = (activity.data ?? []).filter((e) => e.course_id === course.id).slice(0, 8);

  const importPaths = async (paths: string[]) => {
    setBusy(true);
    for (const p of paths) {
      try { await api.addMaterial(course.id, p); toast("ok", `Imported ${p.split(/[\\/]/).pop()}`); }
      catch (e) { toast("err", e instanceof Error ? e.message : "Import failed"); }
    }
    setBusy(false); materials.reload(); changed();
  };
  const pick = async () => window.ua && importPaths(await window.ua.pickFiles("materials"));
  const onDrop = (e: React.DragEvent) => {
    e.preventDefault(); setOver(false);
    if (window.ua) importPaths(Array.from(e.dataTransfer.files).map((f) => window.ua!.pathForFile(f)).filter(Boolean));
  };

  return (
    <>
      <div className="page-head">
        <div>
          <Button variant="ghost" size="sm" onClick={() => go({ name: "courses", courseId: null })} style={{ marginLeft: -12, marginBottom: 8 }}><ArrowLeft size={15} />Courses</Button>
          <h1 className="page-title">{course.name}</h1>
          <p className="page-sub">{course.lessons} {course.lessons === 1 ? "lesson" : "lessons"} · {course.materials} {course.materials === 1 ? "file" : "files"}{total > 0 ? ` · ${fmtDur(total)} recorded` : ""}</p>
        </div>
        <div className="row">
          <Button variant="ghost" size="icon" aria-label="Rename course" onClick={onRename}><Pencil size={16} /></Button>
          <Button variant="ghost" size="icon" aria-label="Delete course" onClick={onDelete} disabled={course.lessons > 0} title={course.lessons > 0 ? "Courses with lessons cannot be deleted" : "Delete course"}><Trash2 size={16} /></Button>
          {recording ? <Button variant="light" onClick={onResume}><span className="dot rec" />Return to lesson</Button>
            : <Button variant="primary" onClick={() => go({ name: "lesson", courseId: course.id, sid: null })} disabled={locked} title={locked ? "Another lesson is being recorded" : undefined}><Mic size={16} />New lesson</Button>}
        </div>
      </div>
      <div className="toolbar"><Segmented<Tab> label="Course sections" value={tab} onChange={setTab} options={[{ id: "overview", label: "Overview" }, { id: "lessons", label: `Lessons${course.lessons ? ` · ${course.lessons}` : ""}` }, { id: "materials", label: `Materials${course.materials ? ` · ${course.materials}` : ""}` }]} /></div>

      {tab === "overview" && (
        <div className="grid cols-2 stagger" style={{ alignItems: "start" }}>
          <Card title="Course information">
            <div className="kv">
              <span>Created</span><span>{toDate(course.created_at)?.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" })}</span>
              <span>Lessons</span><span>{course.lessons}</span>
              <span>Total recorded time</span><span>{total > 0 ? fmtDur(total) : "none yet"}</span>
              <span>Imported materials</span><span>{course.materials}</span>
              <span>Last lesson</span><span>{course.last_lesson ? relTime(course.last_lesson) : "none yet"}</span>
              <span>Latest notes update</span><span>{course.last_notes ? relTime(course.last_notes) : "none yet"}</span>
            </div>
          </Card>
          <Card title="Recent activity"><Timeline events={mine} go={go} empty="Nothing recorded for this course yet." /></Card>
          <Card title="Latest lessons" className="span-2">
            {lessons.data && lessons.data.length > 0 ? <LessonTable lessons={lessons.data.slice(0, 3)} go={go} onResume={onResume} /> : <div className="small faint">No lessons yet. Use “New lesson” to start recording.</div>}
          </Card>
        </div>
      )}

      {tab === "lessons" && (
        <Card className="flush">
          {!lessons.data ? <div style={{ padding: 24 }}><Skeleton h={20} /></div> : lessons.data.length === 0
            ? <Empty icon={<Mic size={22} />} title="No lessons yet">Press “New lesson” to start recording. Finished lessons stay here with their notes.</Empty>
            : <LessonTable lessons={lessons.data} go={go} onResume={onResume} />}
        </Card>
      )}

      {tab === "materials" && (
        <div className="grid cols-2" style={{ alignItems: "start", gridTemplateColumns: "minmax(0,1fr) minmax(0,1.5fr)" }}>
          <Card title="Add files" icon={<FileUp size={15} />}>
            <div className={`dropzone ${over ? "over" : ""}`} onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)} onDrop={onDrop}>
              <div className="small">Drop PDF, PPTX or images here</div>
              <Button size="sm" style={{ marginTop: 12 }} onClick={pick} busy={busy}>Choose files</Button>
            </div>
            <div className="xs faint" style={{ marginTop: 12 }}>Files are kept on this computer. Their text is extracted locally (images are read by the Vision model) and used as context for the notes.</div>
          </Card>
          <Card title="Imported files" className="flush">
            {!materials.data ? <div style={{ padding: 24 }}><Skeleton h={20} /></div> : materials.data.length === 0
              ? <Empty icon={<FileText size={22} />} title="No files yet">Imported files appear here with their size and extraction status.</Empty>
              : <div className="mat-list">{materials.data.map((m: Material) => {
                const Icon = KIND_ICON[m.kind];
                return (
                  <div className="mat-row" key={m.id}>
                    <div className="mat-ico"><Icon size={18} /></div>
                    <div style={{ minWidth: 0, flex: 1 }}>
                      <div className="small truncate" style={{ fontWeight: 500 }}>{m.name}</div>
                      <div className="xs faint">{m.kind.toUpperCase()}{m.pages ? ` · ${m.pages} ${m.kind === "pptx" ? "slides" : "pages"}` : ""} · {m.chars > 0 ? `${m.chars.toLocaleString("en-GB")} characters read` : m.kind === "image" ? (m.status === "done" ? "no readable text" : "waiting for image analysis") : "no text found"}{m.added_at ? ` · added ${relTime(m.added_at)}` : ""}</div>
                    </div>
                    <Button variant="ghost" size="icon sm" aria-label={`Preview ${m.name}`} title="Preview extracted text" onClick={() => setPreview(m.id)}><Eye size={15} /></Button>
                    <Button variant="ghost" size="icon sm" aria-label={`Remove ${m.name}`} onClick={async () => { await api.deleteMaterial(m.id); materials.reload(); changed(); }}><Trash2 size={15} /></Button>
                  </div>
                );
              })}</div>}
          </Card>
        </div>
      )}
      {preview !== null && <Preview id={preview} onClose={() => setPreview(null)} />}
    </>
  );
}

function LessonTable({ lessons, go, onResume }: { lessons: Lesson[]; go: Go; onResume: () => void }) {
  return (
    <table className="table lesson-table">
      <thead><tr><th>Lesson</th><th>Date</th><th>Length</th><th>Status</th><th>Notes</th><th /></tr></thead>
      <tbody>
        {lessons.map((l) => (
          <tr key={l.id} className="click" onClick={() => l.state === "recording" ? onResume() : go({ name: "notes", sid: l.id, from: { name: "courses", courseId: l.course_id } })}>
            <td style={{ fontWeight: 500 }}>{l.title || "Untitled lesson"}</td>
            <td className="muted small">{toDate(l.started_at)?.toLocaleString("en-GB", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" })}</td>
            <td className="tnum muted small">{fmtClock(l.recorded_seconds)}</td>
            <td><Badge tone={STATE_TONE[l.state]}>{l.state}</Badge></td>
            <td className="small">{l.blocks > 0 ? <span className="muted">{l.blocks} {l.blocks === 1 ? "section" : "sections"}</span> : <span className="faint">none yet</span>}</td>
            <td style={{ textAlign: "right" }}><Button size="sm" variant="ghost">{l.state === "recording" ? "Return" : "Open"}</Button></td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Preview({ id, onClose }: { id: number; onClose: () => void }) {
  const p = usePoll(() => api.materialPreview(id), 60000, [id]);
  return (
    <Modal title={p.data?.name ?? "Preview"} onClose={onClose} actions={<Button variant="primary" onClick={onClose}>Close</Button>}>
      {!p.data ? <Skeleton h={80} /> : (
        <div className="stack" style={{ gap: 10 }}>
          <div className="xs faint">{p.data.kind.toUpperCase()}{p.data.pages ? ` · ${p.data.pages} pages/slides` : ""} · {p.data.chars.toLocaleString("en-GB")} characters extracted · status {p.data.status}</div>
          {p.data.text ? <pre className="selectable preview-text">{p.data.text}{p.data.chars > 4000 ? "\n…" : ""}</pre> : <div className="small muted">No text was extracted from this file.</div>}
        </div>
      )}
    </Modal>
  );
}
