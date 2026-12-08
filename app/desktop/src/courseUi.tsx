import { useState } from "react";
import { BookOpen } from "lucide-react";
import { api } from "./api";
import type { Course } from "./types";
import { Button, Field, Modal, useToast } from "./ui";

/** Create a real course (POST /courses). */
export function NewCourseModal({ onClose, onCreated }: { onClose: () => void; onCreated: (id: number) => void }) {
  const toast = useToast();
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const save = async () => {
    if (!name.trim() || busy) return;
    setBusy(true);
    try { const { id } = await api.createCourse(name.trim()); onCreated(id); onClose(); }
    catch (e) { toast("err", e instanceof Error ? e.message : "Could not save the course"); setBusy(false); }
  };
  return (
    <Modal title="New course" onClose={onClose} actions={<><Button variant="ghost" onClick={onClose}>Cancel</Button><Button variant="primary" busy={busy} disabled={!name.trim()} onClick={save}>Create course</Button></>}>
      <Field label="Course name"><input className="input" autoFocus value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Computational Logic" onKeyDown={(e) => e.key === "Enter" && save()} /></Field>
    </Modal>
  );
}

/** Choose one of the real courses (used by "Start a lesson" and "Import materials"). */
export function PickCourseModal({ title, intro, courses, confirm, onPick, onClose }: {
  title: string; intro: string; courses: Course[]; confirm: string; onPick: (c: Course) => void; onClose: () => void;
}) {
  const [id, setId] = useState<number | null>(courses[0]?.id ?? null);
  const c = courses.find((x) => x.id === id);
  return (
    <Modal title={title} onClose={onClose} actions={<><Button variant="ghost" onClick={onClose}>Cancel</Button><Button variant="primary" disabled={!c} onClick={() => c && onPick(c)}>{confirm}</Button></>}>
      <p className="muted small" style={{ margin: "0 0 var(--s-4)" }}>{intro}</p>
      <div className="stack" style={{ gap: 8 }}>
        {courses.map((x) => (
          <button key={x.id} className="chip" aria-pressed={id === x.id} style={{ height: 40, justifyContent: "flex-start", width: "100%" }} onClick={() => setId(x.id)}>
            <BookOpen size={15} /><span className="truncate">{x.name}</span>
          </button>
        ))}
      </div>
    </Modal>
  );
}

export const CourseMark = ({ size = 40 }: { size?: number }) => (
  <div className="course-mark" style={{ width: size, height: size }}><BookOpen size={Math.round(size * 0.45)} /></div>
);
