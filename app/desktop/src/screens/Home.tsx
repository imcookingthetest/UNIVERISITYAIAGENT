import { useState } from "react";
import { ArrowRight, BookOpen, Clock, FileUp, FolderPlus, ListChecks, Mic, NotebookText, Plus, Sparkles, Target } from "lucide-react";
import { api } from "../api";
import type { ActivityEvent, Course } from "../types";
import type { Go } from "../routes";
import { Badge, Button, Card, Empty, Skeleton, fmtDur, relTime, usePoll, useToast } from "../ui";
import { usePrefs } from "../prefs";
import { CourseMark, NewCourseModal, PickCourseModal } from "../courseUi";

export const STATE_TONE: Record<string, "ok" | "warn" | "info" | "err" | ""> = {
  completed: "ok", recording: "err", processing: "info", stopping: "info", reviewing: "info", interrupted: "warn", created: "",
};
const greeting = () => { const h = new Date().getHours(); return h < 5 ? "Good night" : h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening"; };
export const KIND_ICON: Record<string, string> = {
  lesson_started: "Mic", recording_completed: "Square", notes_updated: "Sparkles", photo_processed: "Image", material_imported: "FileUp",
  course_created: "BookOpen", review_completed: "ListChecks", notes_edited: "Pencil", assistant_answered: "Sparkles",
};

export function Timeline({ events, go, empty }: { events: ActivityEvent[]; go: Go; empty: string }) {
  if (!events.length) return <div className="small faint" style={{ padding: "var(--s-4) 0" }}>{empty}</div>;
  return (
    <ol className="timeline stagger">
      {events.map((e, i) => (
        <li key={`${e.kind}-${e.ts}-${i}`} style={{ ["--i" as string]: Math.min(i, 8) }}>
          <span className={`tl-dot ${e.kind}`} />
          <div className="tl-body">
            <div className="small"><b style={{ fontWeight: 500 }}>{e.title}</b></div>
            <div className="xs faint truncate">{[e.detail, e.course && e.course !== e.detail ? e.course : ""].filter(Boolean).join(" · ")}</div>
          </div>
          <span className="xs faint tnum tl-time" title={new Date(e.ts * 1000).toLocaleString("en-GB")}>{relTime(e.ts)}</span>
          {e.session_id && <button className="btn ghost icon sm" aria-label={`Open notes of ${e.detail}`} title="Open notes" onClick={() => go({ name: "notes", sid: e.session_id!, from: { name: "home" } })}><ArrowRight size={14} /></button>}
        </li>
      ))}
    </ol>
  );
}

export function Home({ courses, activeSid, go, onResume, refreshCourses }: {
  courses: Course[]; activeSid: string | null; go: Go; onResume: () => void; refreshCourses: () => void;
}) {
  const toast = useToast();
  const [prefs] = usePrefs();
  const ov = usePoll(api.overview, 5000, []);
  const prov = usePoll(api.providers, 15000, []);
  const [modal, setModal] = useState<null | "course" | "start" | "import">(null);
  const d = ov.data;
  const name = prefs.name.trim().split(/\s+/)[0];
  const pending = d ? d.queue.pending + d.queue.running : 0;
  const usable = prov.data?.providers.filter((p) => p.kind === "real" && p.usable).length ?? 0;
  const week = d ? d.recent_lessons.filter((l) => l.started_at && Date.now() - new Date(l.started_at.replace(" ", "T") + "Z").getTime() < 7 * 86400e3).reduce((n, l) => n + l.recorded_seconds, 0) : 0;
  const firstUse = d !== null && d.counts.courses === 0;
  const sorted = [...courses].sort((a, b) => (b.last_lesson ?? b.created_at).localeCompare(a.last_lesson ?? a.created_at));
  const lastNotes = d?.recent_lessons.find((l) => l.blocks > 0);

  const startFor = (c: Course) => { setModal(null); go({ name: "lesson", courseId: c.id, sid: null }); };
  const importFor = async (c: Course) => {
    setModal(null);
    if (!window.ua) return;
    const paths = await window.ua.pickFiles("materials");
    for (const p of paths) {
      try { await api.addMaterial(c.id, p); toast("ok", `Imported ${p.split(/[\\/]/).pop()} into ${c.name}`); }
      catch (e) { toast("err", e instanceof Error ? e.message : "Import failed"); }
    }
    ov.reload(); refreshCourses();
  };
  const quickStart = () => {
    if (activeSid) return onResume();
    const def = courses.find((c) => c.id === prefs.defaultCourseId) ?? (courses.length === 1 ? courses[0] : null);
    def ? startFor(def) : setModal("start");
  };

  return (
    <div className="page">
      <div className="page-inner">
        <header className="home-head">
          <div>
            <h1 className="home-title">{greeting()}{name ? `, ${name}` : ""}</h1>
            <p className="page-sub">{new Date().toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long" })}. {activeSid ? "A lesson is being recorded right now." : firstUse ? "Let’s set up your first course. It takes a minute." : pending > 0 ? `${pending} ${pending === 1 ? "task is" : "tasks are"} being processed in the background.` : "Everything is up to date. Pick up where you left off."}</p>
          </div>
          <div className="row">
            {courses.length > 0 && <Button size="lg" variant="light" onClick={quickStart}>{activeSid ? <><span className="dot rec" />Return to lesson</> : <><Mic size={17} />Start a lesson</>}</Button>}
          </div>
        </header>

        {firstUse ? (
          <section className="first-use stagger" aria-label="Getting started">
            {[
              { n: 1, icon: <FolderPlus size={20} />, t: "Create a course", s: "A course groups its materials, lessons and notes.", b: <Button variant="primary" onClick={() => setModal("course")}><Plus size={16} />New course</Button> },
              { n: 2, icon: <FileUp size={20} />, t: "Import material", s: "Add PDF, PPTX or image files. They become context for the notes.", b: <Button disabled title="Create a course first">Import files</Button> },
              { n: 3, icon: <Mic size={20} />, t: "Start the first lesson", s: "Record, and watch the transcript and notes build up live.", b: <Button disabled title="Create a course first">Start a lesson</Button> },
            ].map((x, i) => (
              <div className="step" key={x.n} style={{ ["--i" as string]: i }}>
                <div className="step-n">{x.icon}<span className="small faint">Step {x.n}</span></div>
                <h3>{x.t}</h3><p className="muted small">{x.s}</p>{x.b}
              </div>
            ))}
          </section>
        ) : (
          <>
            <section className="stats stagger" aria-label="Overview">
              {!d ? [0, 1, 2, 3].map((i) => <div key={i} className="stat"><Skeleton h={14} w={90} /><Skeleton h={34} w={60} /></div>) : <>
                <Stat i={0} icon={<BookOpen size={15} />} label="Active courses" value={d.counts.courses} hint={`${d.counts.materials} imported ${d.counts.materials === 1 ? "file" : "files"}`} onClick={() => go({ name: "courses", courseId: null })} />
                <Stat i={1} icon={<Clock size={15} />} label="Saved lessons" value={d.counts.completed} hint={`${d.counts.lessons} in total`} onClick={() => go({ name: "activity" })} />
                <Stat i={2} icon={<ListChecks size={15} />} label="Processing tasks" value={pending} hint={d.queue.waiting > 0 ? `${d.queue.waiting} waiting for a provider` : d.queue.failed > 0 ? `${d.queue.failed} failed` : "queue is clear"} tone={d.queue.failed ? "err" : d.queue.waiting ? "warn" : ""} onClick={() => go({ name: "activity" })} />
                <Stat i={3} icon={<NotebookText size={15} />} label="Last notes update" value={d.last_notes_update ? relTime(d.last_notes_update) : "None yet"} small hint={`${d.counts.notes} ${d.counts.notes === 1 ? "lesson has" : "lessons have"} notes`} onClick={() => go({ name: "library" })} />
              </>}
            </section>

            <section className="status-strip" aria-label="Application status">
              <span className="row small"><span className="dot ok" />Local backend running</span>
              <span className="row small"><span className={`dot ${usable ? "ok" : "warn"}`} />{prov.data ? (usable ? `${usable} AI ${usable === 1 ? "model" : "models"} ready` : "No AI model is ready: tasks wait until one is available") : "Checking providers…"}</span>
              {prefs.weeklyGoalH > 0 && <span className="row small"><Target size={14} />This week {fmtDur(week)} of {prefs.weeklyGoalH} h</span>}
              <span className="spacer" />
              <button className="btn ghost sm" onClick={() => go({ name: "settings", section: "providers" })}>Provider settings</button>
            </section>

            <section className="section">
              <h2 className="section-title">Continue learning<span className="more"><Button variant="ghost" size="sm" onClick={() => go({ name: "courses", courseId: null })}>All courses <ArrowRight size={14} /></Button></span></h2>
              {d && d.recent_lessons.length > 0 ? (
                <div className="grid cols-3 stagger">
                  {d.recent_lessons.slice(0, 3).map((l, i) => (
                    <Card key={l.id} className="interactive lesson-card" style={{ ["--i" as string]: i }}
                      onClick={() => l.state === "recording" ? onResume() : go({ name: "notes", sid: l.id, from: { name: "home" } })}>
                      <div className="row"><Badge tone={STATE_TONE[l.state]}>{l.state === "recording" ? "● recording" : l.state}</Badge><span className="spacer" /><span className="xs faint">{relTime(l.started_at)}</span></div>
                      <div className="lc-title">{l.title || "Untitled lesson"}</div>
                      <div className="small muted truncate">{l.course}</div>
                      <div className="xs faint lc-meta">{fmtDur(l.recorded_seconds)} · {l.blocks > 0 ? `${l.blocks} note ${l.blocks === 1 ? "section" : "sections"}` : "no notes yet"}{l.notes_updated ? ` · updated ${relTime(l.notes_updated)}` : ""}</div>
                    </Card>
                  ))}
                </div>
              ) : <Card><Empty icon={<Mic size={20} />} title="No lessons yet">Start your first lesson from a course. It will appear here with its notes.</Empty></Card>}
              <div className="grid cols-3 stagger" style={{ marginTop: "var(--s-4)" }}>
                {sorted.slice(0, 3).map((c, i) => (
                  <Card key={c.id} className="interactive tight course-row" style={{ ["--i" as string]: i }} onClick={() => go({ name: "courses", courseId: c.id })}>
                    <div className="row"><CourseMark size={38} /><div style={{ minWidth: 0 }}><div className="truncate" style={{ fontWeight: 500 }}>{c.name}</div>
                      <div className="xs faint">{c.lessons} {c.lessons === 1 ? "lesson" : "lessons"} · {c.materials} {c.materials === 1 ? "file" : "files"}{c.last_lesson ? ` · ${relTime(c.last_lesson)}` : ""}</div></div></div>
                  </Card>
                ))}
              </div>
            </section>

            <div className="home-cols section">
              <section>
                <h2 className="section-title">Quick actions</h2>
                <div className="qa-grid stagger">
                  {[
                    { i: <Plus size={18} />, t: "New course", s: "Create an empty course", f: () => setModal("course") },
                    { i: <Mic size={18} />, t: activeSid ? "Return to lesson" : "Start a lesson", s: activeSid ? "A lesson is recording" : "Record a new lecture", f: quickStart },
                    { i: <FileUp size={18} />, t: "Import materials", s: "PDF, PPTX or images", f: () => (courses.length === 1 ? importFor(courses[0]) : setModal("import")) },
                    { i: <NotebookText size={18} />, t: "Open recent notes", s: lastNotes ? lastNotes.title || "Untitled lesson" : "No notes yet", f: () => lastNotes ? go({ name: "notes", sid: lastNotes.id, from: { name: "home" } }) : go({ name: "library" }) },
                  ].map((a, i) => (
                    <button key={a.t} className="qa" style={{ ["--i" as string]: i }} onClick={a.f}>{a.i}<span><b>{a.t}</b><span className="xs faint truncate" style={{ display: "block" }}>{a.s}</span></span></button>
                  ))}
                </div>
              </section>
              <section>
                <h2 className="section-title">Recent activity<span className="more"><Button variant="ghost" size="sm" onClick={() => go({ name: "activity" })}>View all <ArrowRight size={14} /></Button></span></h2>
                <Card className="tight"><Timeline events={d?.activity.slice(0, 7) ?? []} go={go} empty="Activity appears here as you record lessons, import files and edit notes." /></Card>
              </section>
            </div>
          </>
        )}
        <div className="xs faint" style={{ marginTop: "var(--s-10)", display: "flex", gap: 8, alignItems: "center" }}><Sparkles size={12} />English-only interface · all data stays on this computer</div>
      </div>
      {modal === "course" && <NewCourseModal onClose={() => setModal(null)} onCreated={(id) => { refreshCourses(); ov.reload(); go({ name: "courses", courseId: id }); }} />}
      {modal === "start" && <PickCourseModal title="Start a lesson" intro="Which course is this lesson for?" courses={courses} confirm="Continue" onPick={startFor} onClose={() => setModal(null)} />}
      {modal === "import" && <PickCourseModal title="Import materials" intro="Files are added to the course you choose and used as context for its notes." courses={courses} confirm="Choose files" onPick={importFor} onClose={() => setModal(null)} />}
    </div>
  );
}

function Stat({ icon, label, value, hint, onClick, i, tone = "", small = false }: { icon: React.ReactNode; label: string; value: React.ReactNode; hint: string; onClick: () => void; i: number; tone?: "" | "warn" | "err"; small?: boolean }) {
  return (
    <button className={`stat ${tone}`} onClick={onClick} style={{ ["--i" as string]: i }}>
      <span className="label-caps row" style={{ gap: 6 }}>{icon}{label}</span>
      <span className={`stat-v tnum ${small ? "small-v" : ""}`}>{value}</span>
      <span className="xs faint stat-hint">{hint}</span>
    </button>
  );
}
