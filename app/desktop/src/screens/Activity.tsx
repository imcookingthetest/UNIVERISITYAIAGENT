import { useState } from "react";
import { AlertTriangle, CheckCircle2, Hourglass, ListChecks, RefreshCw } from "lucide-react";
import { api } from "../api";
import type { Go } from "../routes";
import { Badge, Button, Card, Empty, Segmented, Skeleton, relTime, usePoll } from "../ui";
import { Timeline } from "./Home";

type Tab = "all" | "pending" | "history";

export function ActivityScreen({ go }: { go: Go }) {
  const ov = usePoll(api.overview, 4000, []);
  const all = usePoll(() => api.lessons(), 8000, []);
  const completed = (all.data ?? []).filter((l) => l.state === "completed");
  const act = usePoll(() => api.activity(120), 6000, []);
  const [tab, setTab] = useState<Tab>("all");
  const d = ov.data;
  const lessons = (d?.recent_lessons ?? []).filter((l) => ["recording", "processing", "stopping", "reviewing"].includes(l.state));
  const q = d?.queue;

  return (
    <div className="page">
      <div className="page-inner">
        <div className="page-head"><div><h1 className="page-title">Activity</h1><p className="page-sub">What happened, and what the agents are still working on. Everything here comes from saved records.</p></div>
          <Button size="sm" onClick={() => { ov.reload(); act.reload(); }}><RefreshCw size={14} />Refresh</Button></div>

        <div className="grid cols-4 stagger" style={{ marginBottom: "var(--s-6)" }}>
          {[
            { i: <Hourglass size={15} />, l: "Pending or running", v: q ? q.pending + q.running : "–", h: q?.waiting ? `${q.waiting} waiting for a provider` : "tasks in the queue" },
            { i: <AlertTriangle size={15} />, l: "Failed tasks", v: q?.failed ?? "–", h: q?.failed ? "open the lesson to retry" : "none" },
            { i: <CheckCircle2 size={15} />, l: "Completed lessons", v: d?.counts.completed ?? "–", h: `${d?.counts.lessons ?? 0} lessons in total` },
            { i: <ListChecks size={15} />, l: "Lessons with notes", v: d?.counts.notes ?? "–", h: "see My Notes" },
          ].map((s, i) => <div className="stat static" key={s.l} style={{ ["--i" as string]: i }}><span className="label-caps row" style={{ gap: 6 }}>{s.i}{s.l}</span><span className="stat-v tnum">{s.v}</span><span className="xs faint">{s.h}</span></div>)}
        </div>

        <div className="toolbar"><Segmented<Tab> label="Activity view" value={tab} onChange={setTab} options={[{ id: "all", label: "Timeline" }, { id: "pending", label: `In progress${lessons.length ? ` · ${lessons.length}` : ""}` }, { id: "history", label: "Completed lessons" }]} /></div>

        {tab === "all" && <Card>{!act.data ? <Skeleton h={80} /> : <Timeline events={act.data} go={go} empty="No activity yet. Recording a lesson, importing a file or editing notes will show up here." />}</Card>}

        {tab === "pending" && (lessons.length === 0 && !(q && q.pending + q.running + q.failed > 0)
          ? <Card><Empty icon={<CheckCircle2 size={22} />} title="Nothing is being processed">All lessons are finished and the task queue is clear.</Empty></Card>
          : <div className="stack">
            {lessons.map((l) => (
              <Card key={l.id} className="interactive tight" onClick={() => l.state === "recording" ? go({ name: "lesson", courseId: l.course_id, sid: l.id }) : go({ name: "notes", sid: l.id, from: { name: "activity" } })}>
                <div className="row"><div style={{ flex: 1, minWidth: 0 }}><div style={{ fontWeight: 500 }}>{l.title || "Untitled lesson"}</div><div className="small muted">{l.course} · started {relTime(l.started_at)}</div></div>
                  <Badge tone={l.state === "recording" ? "err" : "info"}>{l.state === "recording" ? "● recording" : l.state}</Badge></div>
              </Card>
            ))}
            {q && (q.pending + q.running > 0 || q.failed > 0) && <div className="callout info"><span>{q.pending + q.running} {q.pending + q.running === 1 ? "task is" : "tasks are"} queued or running{q.waiting ? `, ${q.waiting} waiting for a provider or quota` : ""}{q.failed ? `; ${q.failed} failed and can be retried from the lesson’s Agent Activity Center` : ""}.</span></div>}
          </div>)}

        {tab === "history" && (
          <Card className="flush">
            {!all.data ? <div style={{ padding: 24 }}><Skeleton h={20} /></div> : completed.length === 0
              ? <Empty icon={<CheckCircle2 size={22} />} title="No completed lessons yet">A lesson appears here once its transcript, notes and review are finished.</Empty>
              : <table className="table lesson-table"><thead><tr><th>Lesson</th><th>Course</th><th>Started</th><th>Notes</th></tr></thead><tbody>
                {completed.map((l) => (
                  <tr key={l.id} className="click" onClick={() => go({ name: "notes", sid: l.id, from: { name: "activity" } })}>
                    <td style={{ fontWeight: 500 }}>{l.title || "Untitled lesson"}</td><td className="muted small">{l.course}</td><td className="muted small">{relTime(l.started_at)}</td><td className="small muted">{l.blocks} {l.blocks === 1 ? "section" : "sections"}</td>
                  </tr>))}
              </tbody></table>}
          </Card>
        )}
      </div>
    </div>
  );
}
