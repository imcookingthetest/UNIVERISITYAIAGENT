// Local profile and preferences. Stored only on this computer (renderer localStorage inside the app's own profile folder):
// there is no account, no cloud, nothing leaves the machine.
import { useSyncExternalStore } from "react";

export interface Prefs {
  name: string;
  density: "comfortable" | "compact";
  motion: "system" | "reduced" | "full";
  notesDensity: "comfortable" | "compact";
  notesFolded: boolean;                  // open notes with sections collapsed
  startPage: "home" | "courses" | "notes";
  defaultCourseId: number | null;
  notifyDone: boolean;                   // in-app notice when a lesson finishes processing
  sidebarCollapsed: boolean;
  quotaOpen: boolean;                    // quota box next to the profile: list open or closed
  weeklyGoalH: number;                   // 0 = off; compared with real recorded time of the last 7 days
}

export const DEFAULTS: Prefs = {
  name: "", density: "comfortable", motion: "system", notesDensity: "comfortable", notesFolded: false, startPage: "home",
  defaultCourseId: null, notifyDone: true, sidebarCollapsed: false, quotaOpen: true, weeklyGoalH: 0,
};

const KEY = "ua.profile.v1";
const listeners = new Set<() => void>();
let state: Prefs = load();

function load(): Prefs {
  try { return { ...DEFAULTS, ...JSON.parse(localStorage.getItem(KEY) ?? "{}") }; } catch { return { ...DEFAULTS }; }
}

export function applyPrefs(p: Prefs = state) {
  const r = document.documentElement;
  r.dataset.density = p.density;
  r.dataset.motion = p.motion;
  r.dataset.notes = p.notesDensity;
}

export function setPrefs(patch: Partial<Prefs>) {
  state = { ...state, ...patch };
  try { localStorage.setItem(KEY, JSON.stringify(state)); } catch { /* storage full or disabled: keep in memory */ }
  applyPrefs();
  listeners.forEach((l) => l());
}

export const getPrefs = () => state;
export function usePrefs(): [Prefs, typeof setPrefs] {
  const p = useSyncExternalStore((cb) => { listeners.add(cb); return () => { listeners.delete(cb); }; }, () => state);
  return [p, setPrefs];
}

export const initials = (name: string) => (name.trim().split(/\s+/).slice(0, 2).map((w) => w[0]?.toUpperCase() ?? "").join("") || "U");
