export type SettingsSection = "general" | "profile" | "appearance" | "audio" | "providers" | "models" | "usage" | "storage" | "about";

export type Route =
  | { name: "home" }
  | { name: "courses"; courseId: number | null }
  | { name: "lesson"; courseId: number; sid: string | null }
  | { name: "notes"; sid: string; from: Route }
  | { name: "library" }
  | { name: "activity" }
  | { name: "log" }
  | { name: "settings"; section: SettingsSection };

export type Go = (r: Route) => void;
