import { useCallback, useEffect, useRef, useState } from "react";
import { Activity, BookOpen, GraduationCap, LayoutDashboard, Mic, NotebookText, PanelLeftClose, PanelLeftOpen, ScrollText, Settings as SettingsIcon } from "lucide-react";
import { api, configureBackend } from "./api";
import type { Backend, Course } from "./types";
import { Badge, Button, Dot, ToastProvider, useToast, Avatar } from "./ui";
import { applyPrefs, getPrefs, initials, usePrefs } from "./prefs";
import type { Route } from "./routes";
import { SidebarQuota } from "./SidebarQuota";
import { Home } from "./screens/Home";
import { Courses } from "./screens/Courses";
import { NotesLibrary } from "./screens/NotesLibrary";
import { ActivityScreen } from "./screens/Activity";
import { LogScreen } from "./screens/LogScreen";
import { LessonScreen } from "./screens/Lesson";
import { NotesEditor } from "./screens/NotesEditor";
import { Settings } from "./screens/Settings";

// In a plain browser (development only) the backend location comes from the URL: ?port=…&token=…
function devBackend(): Backend | null {
  const q = new URLSearchParams(location.search);
  return q.get("port") ? { port: Number(q.get("port")), token: q.get("token") ?? "", status: "ready", error: null } : null;
}

const startRoute = (): Route => {
  const p = getPrefs().startPage;
  return p === "courses" ? { name: "courses", courseId: null } : p === "notes" ? { name: "library" } : { name: "home" };
};

function NavItem({ to, icon, label, current, count, collapsed, go }: { to: Route; icon: React.ReactNode; label: string; current: boolean; count?: React.ReactNode; collapsed: boolean; go: (r: Route) => void }) {
  return <button className="nav-item" title={collapsed ? label : undefined} aria-current={current ? "page" : undefined} onClick={() => go(to)}>{icon}<span className="label-t">{label}</span>{count !== undefined && <span className="count">{count}</span>}</button>;
}

export default function App() {
  return <ToastProvider><Root /></ToastProvider>;
}

function Root() {
  const toast = useToast();
  const [prefs, setPrefs] = usePrefs();
  const [backend, setBackend] = useState<Backend | null>(devBackend());
  const [route, setRoute] = useState<Route>(startRoute);
  const [active, setActive] = useState<{ sid: string; courseId: number; state: string } | null>(null);
  const [courses, setCourses] = useState<Course[]>([]);
  const [mock, setMock] = useState(false);
  const scrollKey = useRef(0);

  useEffect(() => { applyPrefs(); }, []);
  useEffect(() => {
    if (!window.ua) return;
    window.ua.getBackend().then(setBackend);
    return window.ua.onBackendStatus(setBackend);
  }, []);

  const ready = backend?.status === "ready" && backend.port !== null;
  if (ready) configureBackend(backend!); // synchronous: child effects run before this component's effects

  // Restore a lesson that is still recording after the window was reloaded
  useEffect(() => {
    if (!ready) return;
    api.lessons().then((ls) => {
      const rec = ls.find((l) => l.state === "recording");
      if (rec) setActive({ sid: rec.id, courseId: rec.course_id, state: "recording" });
    }).catch(() => undefined);
    api.health().then((h) => setMock(h.allow_mock)).catch(() => undefined);
  }, [ready]);

  const loadCourses = useCallback(() => api.courses().then(setCourses).catch(() => undefined), []);
  useEffect(() => { if (ready) { loadCourses(); const id = setInterval(loadCourses, 5000); return () => clearInterval(id); } }, [ready, loadCourses]);

  // Stop tracking the active lesson once it is finished
  useEffect(() => {
    if (!ready || !active) return;
    const id = setInterval(() => api.session(active.sid).then((s) => {
      if (s.state === "completed" || s.state === "interrupted") {
        setActive((a) => (a?.sid === active.sid ? null : a));
        if (s.state === "completed" && getPrefs().notifyDone) toast("ok", `“${s.title || "Lesson"}” finished processing. The notes are ready.`);
      }
    }).catch(() => undefined), 4000);
    return () => clearInterval(id);
  }, [ready, active, toast]);

  const go = useCallback((r: Route) => { scrollKey.current++; setRoute(r); }, []);

  if (!backend || backend.status === "starting" || backend.status === "stopping") {
    return <div className="splash"><div className="stack" style={{ alignItems: "center" }}><div className="spinner" /><div className="muted small">Starting University Agent…</div></div></div>;
  }
  if (backend.status === "error" || !ready) {
    return (
      <div className="splash"><div className="stack" style={{ alignItems: "center", maxWidth: 480 }}>
        <Dot tone="err" /><strong>The local backend is not running</strong>
        <div className="muted small selectable">{backend.error ?? "Unknown error"}</div>
        <Button variant="primary" onClick={() => window.ua?.restartBackend()}>Try again</Button>
      </div></div>
    );
  }

  const course = (id: number) => courses.find((c) => c.id === id);
  const lessonCourse = route.name === "lesson" ? course(route.courseId) : undefined;
  const cur = (n: Route["name"]) => route.name === n || (n === "library" && route.name === "notes");
  const onProfile = route.name === "settings" && route.section === "profile";
  const collapsed = prefs.sidebarCollapsed;
  const NavBtn = (p: { to: Route; icon: React.ReactNode; label: string; current: boolean; count?: React.ReactNode }) => NavItem({ ...p, collapsed, go });
  const crumb = route.name === "courses" ? (route.courseId ? ["Courses", course(route.courseId)?.name ?? ""] : ["Courses"])
    : route.name === "lesson" ? ["Courses", lessonCourse?.name ?? "", route.sid ? "Live lesson" : "New lesson"]
      : route.name === "notes" ? ["My Notes", "Editor"] : route.name === "library" ? ["My Notes"] : route.name === "activity" ? ["Activity"]
        : route.name === "log" ? ["Log"] : route.name === "settings" ? ["Settings"] : ["Home"];

  return (
    <div className={`shell ${collapsed ? "collapsed" : ""}`}>
      <aside className="sidebar">
        <div className="brand"><div className="brand-mark"><GraduationCap size={18} /></div><span className="brand-name">University Agent</span></div>
        <nav className="nav" aria-label="Main">
          {NavBtn({ to: { name: "home" }, icon: <LayoutDashboard size={18} />, label: "Home", current: cur("home") })}
          {NavBtn({ to: { name: "courses", courseId: null }, icon: <BookOpen size={18} />, label: "Courses", current: cur("courses"), count: courses.length || "" })}
          {NavBtn({ to: { name: "library" }, icon: <NotebookText size={18} />, label: "My Notes", current: cur("library") })}
          {NavBtn({ to: { name: "activity" }, icon: <Activity size={18} />, label: "Activity", current: cur("activity") })}
          {NavBtn({ to: { name: "log" }, icon: <ScrollText size={18} />, label: "Log", current: cur("log") })}
          {active && <>
            <div className="nav-sep" />
            {NavBtn({ to: { name: "lesson", courseId: active.courseId, sid: active.sid }, icon: <Mic size={18} />, label: "Current lesson", current: cur("lesson"), count: <Dot tone={active.state === "recording" ? "rec" : "work"} /> })}
          </>}
          <div className="nav-sep" />
          {NavBtn({ to: { name: "settings", section: "general" }, icon: <SettingsIcon size={18} />, label: "Settings", current: route.name === "settings" && !onProfile })}
        </nav>
        <div className="sidebar-foot">
          {mock && !collapsed && <div className="side-note"><Badge tone="mock">MOCK providers on</Badge></div>}
          <SidebarQuota collapsed={collapsed} open={prefs.quotaOpen} onToggle={() => setPrefs({ quotaOpen: !prefs.quotaOpen })} onOpenUsage={() => go({ name: "settings", section: "usage" })} />
          <button className="profile-btn" aria-current={onProfile ? "page" : undefined} title="Profile" onClick={() => go({ name: "settings", section: "profile" })}>
            <Avatar text={initials(prefs.name)} />
            <span className="who" style={{ minWidth: 0 }}><span className="small truncate" style={{ display: "block", fontWeight: 500 }}>{prefs.name.trim() || "Your profile"}</span><span className="xs faint">Local profile</span></span>
          </button>
          <button className="nav-item" aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"} title={collapsed ? "Expand sidebar" : "Collapse sidebar"} onClick={() => setPrefs({ sidebarCollapsed: !collapsed })}>
            {collapsed ? <PanelLeftOpen size={18} /> : <PanelLeftClose size={18} />}<span className="label-t">Collapse</span>
          </button>
        </div>
      </aside>
      <main className="main">
        <div className="topbar">
          <div className="crumbs">{crumb.filter(Boolean).map((c, i, a) => <span key={i}>{i === a.length - 1 ? <b>{c}</b> : <>{c} <span aria-hidden>/</span></>} </span>)}</div>
          <span className="spacer" />
          {active && route.name !== "lesson" && <button className="status-pill rec" onClick={() => go({ name: "lesson", courseId: active.courseId, sid: active.sid })}><Dot tone={active.state === "recording" ? "rec" : "work"} />{active.state === "recording" ? "Recording · return to lesson" : "Finishing lesson · open"}</button>}
          <span className="status-pill" title="The local backend is running on this computer"><Dot tone="ok" />Local</span>
        </div>
        <div className="route" key={`${route.name}-${route.name === "courses" ? route.courseId : route.name === "notes" ? route.sid : route.name === "lesson" ? route.sid ?? "new" : route.name === "settings" ? route.section : ""}`}>
          {route.name === "home" && <Home courses={courses} activeSid={active?.sid ?? null} go={go} onResume={() => active && go({ name: "lesson", courseId: active.courseId, sid: active.sid })} refreshCourses={loadCourses} />}
          {route.name === "courses" && <Courses selected={route.courseId} go={go} recordingCourseId={active?.courseId ?? null} onResume={() => active && go({ name: "lesson", courseId: active.courseId, sid: active.sid })} />}
          {route.name === "library" && <NotesLibrary go={go} />}
          {route.name === "activity" && <ActivityScreen go={go} />}
          {route.name === "log" && <LogScreen />}
          {route.name === "lesson" && lessonCourse && (
            <LessonScreen course={lessonCourse} sessionId={route.sid}
              onStarted={(sid) => { setActive({ sid, courseId: lessonCourse.id, state: "recording" }); go({ name: "lesson", courseId: lessonCourse.id, sid }); }}
              onOpenNotes={(sid) => go({ name: "notes", sid, from: { name: "courses", courseId: lessonCourse.id } })} />
          )}
          {route.name === "notes" && <NotesEditor sid={route.sid} onBack={() => go(route.from)} />}
          {route.name === "settings" && <Settings backend={backend} section={route.section} go={go} />}
        </div>
      </main>
    </div>
  );
}


