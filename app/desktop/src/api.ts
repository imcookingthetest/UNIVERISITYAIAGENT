import type { Backend } from "./types";

let base = "";
let token = "";

export function configureBackend(b: Backend) {
  base = `http://127.0.0.1:${b.port}`;
  token = b.token;
}

export class ApiError extends Error {
  constructor(message: string, public status: number, public errors: { index: number; type: string | null; why: string }[] = [],
    public detail: { errors?: unknown[]; warnings?: string[]; effects?: string[] } = {}) {
    super(message);
  }
}

async function req<T>(method: string, path: string, body?: unknown): Promise<T> {
  if (!base) throw new ApiError("The local backend is not configured yet.", 0);
  let res: Response;
  try {
    res = await fetch(base + path, {
      method,
      headers: { "x-ua-token": token, ...(body !== undefined ? { "content-type": "application/json" } : {}) },
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new ApiError("The local backend is not responding.", 0);
  }
  if (!res.ok) {
    let msg = `Request failed (${res.status})`;
    let errors: { index: number; type: string | null; why: string }[] = [];
    let extra: { errors?: unknown[]; warnings?: string[]; effects?: string[] } = {};
    try {
      const j = await res.json();
      if (typeof j.detail === "string") msg = j.detail;
      else if (j.detail && typeof j.detail.message === "string") { msg = j.detail.message; errors = j.detail.errors ?? []; extra = j.detail; }
    } catch {
      /* keep default */
    }
    throw new ApiError(msg, res.status, errors, extra);
  }
  const ct = res.headers.get("content-type") ?? "";
  return (ct.includes("json") ? res.json() : res.text()) as Promise<T>;
}

// `v` (momento di aggiunta) cambia quando la foto viene sostituita: evita l'anteprima vecchia dalla cache del browser
export const imageUrl = (id: number, v?: number | null) => `${base}/images/${id}/file?token=${token}${v ? `&v=${Math.round(v)}` : ""}`;

export const api = {
  health: () => req<import("./types").Health>("GET", "/health"),
  providers: () => req<import("./types").ProvidersInfo>("GET", "/providers"),
  putSecret: (name: string, value: string) => req("PUT", `/secrets/${name}`, { value }),
  deleteSecret: (name: string) => req("DELETE", `/secrets/${name}`),
  checkSecret: (name: string) => req<{ ok: boolean; detail?: string; models?: Record<string, { found: boolean | null }>; configured?: Record<string, boolean> }>("POST", `/secrets/${name}/check`),
  /** Providers with an account guard (Router9, BlazeAPI): `testRequest` false = read-only account check (no credits, no tokens); true = ONE minimal model request. */
  accountVerify: (name: "router9" | "blazeapi" | "bazaarlink", testRequest: boolean) => req<import("./types").Router9Verify>("POST", `/providers/${name}/verify`, { test_request: testRequest }),
  /** Router9 only: the user's written declaration (plan Free, prepaid balance 0). Sends nothing to Router9. */
  declareRouter9: (confirm: string) => req<import("./types").Router9Account>("PUT", "/providers/router9/declaration", { confirm }),
  withdrawRouter9: () => req<import("./types").Router9Account>("DELETE", "/providers/router9/declaration"),
  routing: () => req<import("./types").Routing>("GET", "/routing"),
  gateInfo: () => req<import("./types").GateInfo>("GET", "/providers/gemini/billing-gate"),
  openGate: (project: string, confirm: string) => req<import("./types").GateInfo>("PUT", "/providers/gemini/billing-gate", { project, confirm }),
  closeGate: () => req<import("./types").GateInfo>("DELETE", "/providers/gemini/billing-gate"),
  setThresholds: (warn: number, discretionary_stop: number, hard_stop: number) =>
    req<import("./types").NeuronQuotaInfo>("PUT", "/quota/cloudflare/thresholds", { warn, discretionary_stop, hard_stop }),
  setBaseline: (dashboard_total: number, note?: string) =>
    req<{ external: number; app_recorded: number; dashboard_below_ledger: boolean }>("PUT", "/quota/cloudflare/baseline", { dashboard_total, note: note ?? null }),
  confirmPlan: (free: boolean, allocation?: number) => req<import("./types").NeuronQuotaInfo>("PUT", "/quota/cloudflare/plan", { free, allocation: allocation ?? null }),
  setProfile: (profile: string) => req("PUT", "/routing/profile", { profile }),
  setProviderEnabled: (name: string, enabled: boolean) => req<{ provider: string; enabled: boolean; gate_open: boolean | null }>("PUT", `/providers/${name}/enabled`, { enabled }),
  setModelLimits: (provider: string, model: string, limits: { rpm?: number; tpm?: number; rpd?: number }) =>
    req<{ limits: import("./types").ModelLimits }>("PUT", `/models/${provider}/${model}/limits`, limits),
  resetModelLimits: (provider: string, model: string) => req<{ limits: import("./types").ModelLimits }>("DELETE", `/models/${provider}/${model}/limits`),
  usage: (sid?: string, limit = 60) => req<import("./types").UsageDashboard>("GET", `/usage?limit=${limit}${sid ? `&sid=${encodeURIComponent(sid)}` : ""}`),
  usageSummary: () => req<{ providers: import("./types").QuotaSummaryItem[] }>("GET", "/usage/summary"),
  configAgents: () => req<import("./types").AgentsConfigInfo>("GET", "/config/agents"),
  validateAgents: (agents: Record<string, import("./types").AgentDraft>, orchestrator: import("./types").OrchValues = {}) =>
    req<import("./types").AgentsValidation>("POST", "/config/agents/validate", { agents, orchestrator }),
  /** Saves and uses a profile of the person's own: `profile` updates one that exists, `name` creates a new one. */
  applyAgents: (agents: Record<string, import("./types").AgentDraft>, base: string | null, acknowledge: boolean,
    extra: { orchestrator?: import("./types").OrchValues; profile?: string; name?: string } = {}) =>
    req<import("./types").AgentsValidation & { cancelled_tasks: number; profile: string }>("PUT", "/config/agents", { agents, base, acknowledge, ...extra }),
  renameProfile: (key: string, name: string) => req<{ key: string; name: string }>("PATCH", `/config/profiles/${encodeURIComponent(key)}`, { name }),
  deleteProfile: (key: string) => req<{ deleted: boolean; now_using: string | null }>("DELETE", `/config/profiles/${encodeURIComponent(key)}`),
  devices: () => req<import("./types").Devices>("GET", "/audio/devices"),
  setDevice: (index: number | null) => req("PUT", "/audio/device", { index }),
  level: () => req<{ peak: number }>("GET", "/audio/level"),
  courses: () => req<import("./types").Course[]>("GET", "/courses"),
  createCourse: (name: string) => req<{ id: number }>("POST", "/courses", { name }),
  renameCourse: (id: number, name: string) => req("PATCH", `/courses/${id}`, { name }),
  deleteCourse: (id: number) => req("DELETE", `/courses/${id}`),
  materials: (cid: number) => req<import("./types").Material[]>("GET", `/courses/${cid}/materials`),
  addMaterial: (cid: number, path: string) => req<{ id: number }>("POST", `/courses/${cid}/materials`, { path }),
  materialPreview: (id: number) => req<import("./types").MaterialPreview>("GET", `/materials/${id}/preview`),
  deleteMaterial: (id: number) => req("DELETE", `/materials/${id}`),
  lessons: (courseId?: number) => req<import("./types").Lesson[]>("GET", `/lessons${courseId ? `?course_id=${courseId}` : ""}`),
  startLesson: (course_id: number, title: string) => req<{ id: string }>("POST", "/sessions", { course_id, title }),
  stopLesson: (sid: string) => req<import("./types").SessionStatus>("POST", `/sessions/${sid}/stop`),
  session: (sid: string) => req<import("./types").SessionStatus>("GET", `/sessions/${sid}`),
  transcript: (sid: string) => req<{ segments: import("./types").Segment[] }>("GET", `/sessions/${sid}/transcript`),
  notes: (sid: string) => req<import("./types").NotesPayload>("GET", `/sessions/${sid}/notes`),
  editBlock: (sid: string, bid: string, markdown: string, flatten = false) => req("PUT", `/sessions/${sid}/blocks/${bid}`, { markdown, flatten }),
  editElements: (sid: string, bid: string, elements: unknown[], heading?: string) =>
    req<{ ok: boolean; elements: import("./types").RichElement[] }>("PUT", `/sessions/${sid}/blocks/${bid}/elements`, { elements, heading: heading ?? null }),
  addBlock: (sid: string, heading: string, markdown: string) => req<{ id: string }>("POST", `/sessions/${sid}/blocks`, { heading, markdown }),
  refreshNotes: (sid: string) => req("POST", `/sessions/${sid}/notes/refresh`),
  exportMarkdown: (sid: string) => req<string>("GET", `/sessions/${sid}/export`),
  exportFile: (sid: string) => req<{ path: string }>("POST", `/sessions/${sid}/export-file`),
  exportBundle: (sid: string) => req<{ markdown: string; assets: Record<string, string>; binary_assets: Record<string, string> }>("GET", `/sessions/${sid}/export-bundle`),
  transcriptAround: (sid: string, at: number, span = 45) => req<{ segments: import("./types").Segment[] }>("GET", `/sessions/${sid}/transcript?around=${at}&span=${span}`),
  images: (sid: string) => req<import("./types").SessionImage[]>("GET", `/sessions/${sid}/images`),
  addImagePath: (sid: string, path: string) => req<{ id: number }>("POST", `/sessions/${sid}/images`, { path }),
  addImageData: (sid: string, data_base64: string, ext = ".png") => req<{ id: number }>("POST", `/sessions/${sid}/images`, { data_base64, ext }),
  replaceImage: (id: number, path: string) => req<{ id: number }>("PUT", `/images/${id}`, { path }),
  removeImage: (id: number) => req<{ removed: number }>("DELETE", `/images/${id}`),
  analyzeImage: (id: number) => req<{ sent: boolean }>("POST", `/images/${id}/analyze`),
  retryImage: (id: number) => req<{ retried: number }>("POST", `/images/${id}/retry`),
  overview: () => req<import("./types").Overview>("GET", "/overview"),
  activity: (limit = 80) => req<import("./types").ActivityEvent[]>("GET", `/activity?limit=${limit}`),
  logs: (p: { q?: string; status?: string; range?: string; model?: string; agent?: string; limit?: number; per_model?: number }) => {
    const qs = new URLSearchParams();
    for (const [k, v] of Object.entries(p)) if (v !== undefined && v !== "") qs.set(k, String(v));
    return req<import("./types").LogFeed>("GET", `/logs?${qs}`);
  },
  notesLibrary: () => req<import("./types").NoteLibraryItem[]>("GET", "/notes-library"),
  liveLevel: (sid: string) => req<{ recording: boolean; level: number | null }>("GET", `/sessions/${sid}/level`),
  trace: (sid: string) => req<{ tasks: import("./types").TraceTask[]; calls: import("./types").TraceCall[]; handoffs?: import("./types").Handoff[] }>("GET", `/sessions/${sid}/trace`),
  retryTask: (id: number) => req("POST", `/tasks/${id}/retry`),
  chat: (sid: string) => req<{ messages: import("./types").ChatMessage[] }>("GET", `/sessions/${sid}/chat`),
  sendChat: (sid: string, text: string, image_ids: number[]) => req<{ id: number }>("POST", `/sessions/${sid}/chat`, { text, image_ids }),
  clearChat: (sid: string) => req<{ cleared: number }>("DELETE", `/sessions/${sid}/chat`),
  dbAudit: () => req<import("./types").DbAudit>("GET", "/diagnostics/database"),
};

