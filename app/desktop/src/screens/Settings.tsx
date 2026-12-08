import { useState } from "react";
import { Bell, Boxes, Database, FolderOpen, Gauge, HardDrive, KeyRound, Mic, Palette, RefreshCw, Route, ServerCog, ShieldAlert, SlidersHorizontal, User } from "lucide-react";
import { api } from "../api";
import type { Backend, Course } from "../types";
import type { Go, SettingsSection } from "../routes";
import { Badge, Button, Card, Dot, Field, Modal, Segmented, Switch, Avatar, toDate, usePoll, useToast } from "../ui";
import { initials, usePrefs } from "../prefs";
import { AgentsConfig } from "./AgentsConfig";
import { UsageDashboard } from "./UsageDashboard";
import { AccountCard } from "./ProviderAccounts";
import { gateWhy } from "../gate";

const NAV: { id: SettingsSection; label: string; icon: React.ReactNode }[] = [
  { id: "general", label: "General", icon: <SlidersHorizontal size={16} /> },
  { id: "profile", label: "Profile", icon: <User size={16} /> },
  { id: "appearance", label: "Appearance", icon: <Palette size={16} /> },
  { id: "audio", label: "Audio and recording", icon: <Mic size={16} /> },
  { id: "providers", label: "AI providers", icon: <KeyRound size={16} /> },
  { id: "models", label: "Models and agents", icon: <Route size={16} /> },
  { id: "usage", label: "Usage and quotas", icon: <Gauge size={16} /> },
  { id: "storage", label: "Storage and export", icon: <HardDrive size={16} /> },
  { id: "about", label: "Diagnostics and about", icon: <ServerCog size={16} /> },
];
const Row = ({ name, hint, children }: { name: string; hint?: React.ReactNode; children: React.ReactNode }) => (
  <div className="setting"><div className="grow"><div className="name">{name}</div>{hint && <div className="xs faint" style={{ marginTop: 2 }}>{hint}</div>}</div>{children}</div>
);

export function Settings({ backend, section, go }: { backend: Backend; section: SettingsSection; go: Go }) {
  return (
    <div className="page">
      <div className="page-inner">
        <div className="page-head"><div><h1 className="page-title">{section === "profile" ? "Profile" : "Settings"}</h1><p className="page-sub">{section === "profile" ? "Stored only on this computer. There is no account and nothing is uploaded." : "Preferences, providers, quotas and diagnostics. Every control here is saved and in use."}</p></div></div>
        <div className="settings-layout">
          <nav className="settings-nav" aria-label="Settings sections">
            {NAV.map((n) => <button key={n.id} aria-current={n.id === section ? "page" : undefined} onClick={() => go({ name: "settings", section: n.id })}>{n.icon}{n.label}</button>)}
          </nav>
          <div className="settings-body" key={section}>
            {section === "general" && <General />}
            {section === "profile" && <Profile />}
            {section === "appearance" && <Appearance />}
            {section === "audio" && <Audio />}
            {section === "providers" && <Providers go={go} />}
            {section === "models" && <Models />}
            {section === "usage" && <Usage go={go} />}
            {section === "storage" && <Storage />}
            {section === "about" && <About backend={backend} />}
          </div>
        </div>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ general / profile / appearance (local preferences)
function General() {
  const [p, set] = usePrefs();
  const courses = usePoll(api.courses, 8000, []);
  return (
    <>
      <Card title="Application" icon={<SlidersHorizontal size={15} />}>
        <Row name="Open the app on" hint="The page shown when University Agent starts."><Segmented label="Startup page" value={p.startPage} onChange={(v) => set({ startPage: v })} options={[{ id: "home", label: "Home" }, { id: "courses", label: "Courses" }, { id: "notes", label: "My Notes" }]} /></Row>
        <Row name="Default course" hint="Used by “Start a lesson” so you skip the course choice.">
          <select className="select" aria-label="Default course" style={{ width: 240 }} value={p.defaultCourseId ?? ""} onChange={(e) => set({ defaultCourseId: e.target.value === "" ? null : Number(e.target.value) })}>
            <option value="">Ask every time</option>{courses.data?.map((c: Course) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
        </Row>
        <Row name="Default note view" hint="How a lesson’s notes open in the editor."><Segmented label="Note view" value={p.notesFolded ? "folded" : "open"} onChange={(v) => set({ notesFolded: v === "folded" })} options={[{ id: "open", label: "Sections expanded" }, { id: "folded", label: "Sections collapsed" }]} /></Row>
      </Card>
      <Card title="Notifications" icon={<Bell size={15} />}>
        <Row name="Notice when a lesson is ready" hint="An in-app message when transcription, notes and review are finished."><Switch label="Lesson ready notice" checked={p.notifyDone} onChange={(v) => set({ notifyDone: v })} /></Row>
        <Row name="Windows system notifications" hint="Not implemented yet. Only in-app messages exist."><Badge>Not available</Badge></Row>
      </Card>
      <Card title="Language"><Row name="Interface and notes language" hint="University Agent is English-only by design."><Badge>English (fixed)</Badge></Row></Card>
    </>
  );
}

function Profile() {
  const [p, set] = usePrefs();
  return (
    <>
      <Card>
        <div className="profile-hero">
          <Avatar large text={initials(p.name)} />
          <div style={{ flex: 1, minWidth: 0 }}>
            <Field label="Display name"><input className="input" value={p.name} maxLength={40} placeholder="Your name" onChange={(e) => set({ name: e.target.value })} /></Field>
            <div className="xs faint" style={{ marginTop: 8 }}>Used for the greeting on Home and the avatar initials. Saved on this computer only.</div>
          </div>
        </div>
      </Card>
      <Card title="Study preferences" icon={<User size={15} />}>
        <Row name="Default note density" hint="Applies to every lesson’s notes: text size and spacing."><Segmented label="Note density" value={p.notesDensity} onChange={(v) => set({ notesDensity: v })} options={[{ id: "comfortable", label: "Comfortable" }, { id: "compact", label: "Compact" }]} /></Row>
        <Row name="Preferred view of notes" hint="Open the notes with every section expanded or collapsed."><Segmented label="Notes view" value={p.notesFolded ? "folded" : "open"} onChange={(v) => set({ notesFolded: v === "folded" })} options={[{ id: "open", label: "Expanded" }, { id: "folded", label: "Collapsed" }]} /></Row>
        <Row name="Weekly recording goal" hint="Hours. Home compares it with the time you actually recorded in the last 7 days. 0 turns it off.">
          <input className="input" type="number" min={0} max={80} aria-label="Weekly goal in hours" style={{ width: 96 }} value={p.weeklyGoalH} onChange={(e) => set({ weeklyGoalH: Math.max(0, Math.min(80, Number(e.target.value) || 0)) })} />
        </Row>
      </Card>
    </>
  );
}

function Appearance() {
  const [p, set] = usePrefs();
  return (
    <Card title="Appearance" icon={<Palette size={15} />}>
      <Row name="Theme" hint="Only the dark theme exists. A light theme is not implemented."><Segmented label="Theme" value="dark" onChange={() => undefined} options={[{ id: "dark", label: "Dark" }]} /></Row>
      <Row name="Interface density" hint="Compact reduces spacing to fit more on small screens."><Segmented label="Density" value={p.density} onChange={(v) => set({ density: v })} options={[{ id: "comfortable", label: "Comfortable" }, { id: "compact", label: "Compact" }]} /></Row>
      <Row name="Animations" hint="“System” follows the Windows setting. Reduced removes movement and keeps only instant state changes."><Segmented label="Animations" value={p.motion} onChange={(v) => set({ motion: v })} options={[{ id: "system", label: "System" }, { id: "reduced", label: "Reduced" }, { id: "full", label: "Full" }]} /></Row>
      <Row name="Typeface" hint="Inter (fixed). The note text size is set under Profile → Default note density."><Badge>Inter</Badge></Row>
    </Card>
  );
}

// ------------------------------------------------------------------ audio
function Audio() {
  const devices = usePoll(api.devices, 15000, []);
  const health = usePoll(api.health, 15000, []);
  const lessons = usePoll(() => api.lessons(), 8000, []);
  const [level, setLevel] = useState<number | null>(null);
  const [testing, setTesting] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const rec = lessons.data?.find((l) => l.state === "recording");
  const test = async () => {
    setTesting(true); setErr(null);
    try { for (let i = 0; i < 5; i++) setLevel((await api.level()).peak); }
    catch (e) { setLevel(null); setErr(e instanceof Error ? e.message : "Microphone unavailable"); }
    setTesting(false);
  };
  const noDevice = devices.error !== null || devices.data?.devices.length === 0;
  return (
    <>
      <Card title="Microphone" icon={<Mic size={15} />}>
        <Field label="Recording device">
          <select className="select" value={devices.data?.selected ?? ""} disabled={noDevice} onChange={async (e) => { await api.setDevice(e.target.value === "" ? null : Number(e.target.value)); devices.reload(); }}>
            <option value="">System default</option>{devices.data?.devices.map((d) => <option key={d.index} value={d.index}>{d.name}</option>)}
          </select>
        </Field>
        <div className="row" style={{ marginTop: 14 }}><Button onClick={test} busy={testing} disabled={noDevice || !!rec}><Mic size={15} />Test microphone</Button>
          <div style={{ flex: 1 }}><div className="meter"><div style={{ width: `${Math.min(100, (level ?? 0) * 140)}%`, background: (level ?? 0) > 0.9 ? "var(--warn)" : undefined }} /></div></div></div>
        <div className="xs faint" style={{ marginTop: 8 }}>{err ?? (rec ? "A lesson is recording: the level test is unavailable until it stops." : noDevice ? "No recording device was found." : level === null ? "Speak normally while testing; the bar should move." : level < 0.02 ? "Almost no signal. Check the device and its volume." : "Microphone signal detected.")}</div>
      </Card>
      <Card title="Recording" icon={<Database size={15} />}>
        <div className="kv">
          <span>Format</span><span>16 kHz mono WAV</span>
          <span>Audio blocks</span><span>about 45 s, 1.5 s overlap</span>
          <span>Original recording</span><span>always kept</span>
          <span>Recording status</span><span>{rec ? <Badge tone="err">● recording “{rec.title || "Untitled"}”</Badge> : <Badge>idle</Badge>}</span>
        </div>
        <div className="xs faint selectable" style={{ marginTop: 12, wordBreak: "break-all" }}>Storage: {health.data?.data_dir}\sessions\&lt;lesson&gt;\audio</div>
        {health.data && <div className="row" style={{ marginTop: 10 }}><Button size="sm" onClick={() => window.ua?.reveal(health.data!.data_dir)}><FolderOpen size={14} />Open data folder</Button></div>}
      </Card>
    </>
  );
}

// ------------------------------------------------------------------ providers
const PROVIDER_NAME: Record<string, string> = { cloudflare: "Cloudflare Workers AI", gemini: "Google AI Studio", blazeapi: "BlazeAPI (MiniMax M2.7)", bazaarlink: "BazaarLink", router9: "Router9 (DeepSeek V4 Pro)" };
/** What the user needs to know BEFORE pasting a key: where it comes from, how it looks, and how to limit what it can do. The key itself only ever goes to Windows Credential Manager. */
const KEY_HINT: Record<string, string> = {
  cloudflare: "Create a Workers AI API token in the Cloudflare dashboard and copy your Account ID.",
  gemini: "Create the key in Google AI Studio, in a project without a billing account.",
  router9: "Copy the key from your Router9 dashboard (it starts with sk-r9k-). Keep the account on the Free plan with a prepaid balance of 0.",
  blazeapi: "Create the key in your BlazeAPI dashboard (it starts with blaze-). Use a dedicated key restricted to free/* models with a spend limit of 0 and 10 requests per minute, and never top up a balance. BlazeAPI routes free models through third-party suppliers: do not use it for private lecture content.",
  bazaarlink: "Create the key in your BazaarLink dashboard. Only models with price zero and an id ending in :free are used; never add credit.",
};
function Providers({ go }: { go: Go }) {
  const toast = useToast();
  const info = usePoll(api.providers, 5000, []);
  const routing = usePoll(api.routing, 10000, []);
  const inUse = routing.data?.profile ? routing.data.profiles[routing.data.profile]?.label ?? routing.data.profile : null;
  const gateInfo = usePoll(api.gateInfo, 5000, []);
  const health = usePoll(api.health, 8000, []);
  const [keyName, setKeyName] = useState<string | null>(null);
  const [keyValue, setKeyValue] = useState("");
  const [accountId, setAccountId] = useState("");
  const [checking, setChecking] = useState<string | null>(null);
  const [checks, setChecks] = useState<Record<string, string>>({});
  const [gateProject, setGateProject] = useState("");
  const [gatePhrase, setGatePhrase] = useState("");
  const gate = info.data?.gates?.gemini && { ...info.data.gates.gemini, ...(gateInfo.data ?? {}) };
  const isCf = keyName === "cloudflare";
  const ready = keyValue.trim() !== "" && (!isCf || accountId.trim() !== "");
  const closeForm = () => { setKeyName(null); setKeyValue(""); setAccountId(""); };
  const [removing, setRemoving] = useState<string | null>(null);
  const removeKey = async () => {
    const name = removing;
    setRemoving(null);
    if (!name) return;
    try { await api.deleteSecret(name); setChecks((c) => { const n = { ...c }; delete n[name]; return n; }); info.reload(); toast("ok", "Key removed from Windows Credential Manager"); }
    catch (e) { toast("err", e instanceof Error ? e.message : "Could not remove the key"); }
  };

  const saveKey = async () => {
    if (!keyName || !ready) return;
    const value = isCf ? `${accountId.trim()}:${keyValue.trim()}` : keyValue.trim();
    try { await api.putSecret(keyName, value); closeForm(); info.reload(); toast("ok", "Key stored in Windows Credential Manager"); }
    catch (e) { toast("err", e instanceof Error ? e.message : "Could not store the key"); }
  };
  const checkKey = async (name: string) => {
    setChecking(name);
    try {
      const r = await api.checkSecret(name);
      let msg = r.detail ?? (r.ok ? "OK" : "Check failed");
      const found = r.models ?? (r.configured && Object.fromEntries(Object.entries(r.configured).map(([k, v]) => [k, { found: v }])));
      if (r.ok && found) {
        const missing = Object.entries(found).filter(([, v]) => v.found === false).map(([k]) => k);
        msg += missing.length ? ` · not available: ${missing.join(", ")}` : " · all configured models available";
      }
      setChecks((c) => ({ ...c, [name]: msg }));
    } catch (e) { setChecks((c) => ({ ...c, [name]: e instanceof Error ? e.message : "Check failed" })); }
    finally { setChecking(null); }
  };

  const sw = info.data?.switch ?? {};
  const setSwitch = async (name: string, on: boolean) => {
    try { await api.setProviderEnabled(name, on); info.reload(); toast("ok", `${PROVIDER_NAME[name] ?? name} ${on ? "switched on" : "switched off"}. The saved key was not touched.`); }
    catch (e) { toast("err", e instanceof Error ? e.message : "Could not change the provider"); }
  };
  /** Exactly why a provider does or does not send requests right now. Switching on never overrides the billing protection. */
  const providerLine = (name: string): { tone: "ok" | "warn" | "err" | ""; text: string } => {
    if (!info.data) return { tone: "", text: info.error ? `Could not read the provider state: ${info.error}` : "Loading the provider state…" };
    const on = sw[name] === true || (name !== "bazaarlink" && sw[name] !== false), stored = info.data?.secrets[name]?.stored;
    if (!on) return { tone: "", text: "Turned off. The saved key is kept and no request is sent." };
    if (!stored) return { tone: "warn", text: name === "blazeapi" || name === "router9" || name === "bazaarlink" ? "No key stored yet: add it under API keys and status. Nothing is sent until then." : "Switched on, but no key is stored." };
    if (name === "gemini" && gate && !gate.open) return { tone: "err", text: `Switched on, but no request is sent. ${gateWhy(gate)} The switch cannot open the billing protection; only your declaration below can.` };
    if (name === "router9" || name === "blazeapi" || name === "bazaarlink") {
      const acc = info.data.gates[name];
      if (!acc) return { tone: "warn", text: "Switched on, but the account state is not available." };
      const ready = name === "router9" ? "Ready. Free plan only: the app stops before the shared credits or the 4-hour window run out, and never spends prepaid balance."
        : name === "bazaarlink" ? "Ready. Free models priced at zero only (id ending in :free): the app stops at its own cautious request limits and never uses a balance."
        : "Ready. Free route priced at zero only: the app stops before the daily free tokens or the request rate run out, and never uses a balance.";
      return acc.allowed ? { tone: "ok", text: ready } : { tone: acc.tone === "err" ? "err" : "warn", text: `Switched on, but no request is sent. ${acc.blocked_reason}` };
    }
    return { tone: "ok", text: name === "gemini" ? "Ready. Free tier only; the billing protection is open." : "Ready. Free allocation only (Neurons)." };
  };

  return (
    <>
      <Card title="Your AI profile" icon={<Route size={15} />}>
        <div className="setting" style={{ alignItems: "flex-start" }}>
          <div className="grow">
            <div className="name">{inUse ?? (routing.error ? "Could not read the profile" : "Loading the profile…")}</div>
            <div className="xs faint" style={{ marginTop: 2 }}>A profile is your own setup: which agents are on, which models each one tries and in what order, and how the orchestrator works. Create as many as you like and switch between them. The providers below are shared by every profile.</div>
          </div>
          <Button size="sm" onClick={() => go({ name: "settings", section: "models" })}>Manage profiles</Button>
        </div>
      </Card>
      <Card title="Providers in use" icon={<Boxes size={15} />}>
        <div className="xs faint" style={{ marginBottom: 6 }}>Providers can be on at the same time; each agent picks its own models under Models and agents. Turning a provider off does not delete its key.</div>
        {(["cloudflare", "gemini", "router9", "blazeapi", "bazaarlink"] as const).filter((name) => !info.data || name in sw).map((name) => {
          const line = providerLine(name);
          const isOn = name === "bazaarlink" ? sw[name] === true : sw[name] !== false;
          return (
            <div key={name} className="setting" style={{ alignItems: "flex-start" }}>
              <Dot tone={line.tone} />
              <div className="grow"><div className="name">{PROVIDER_NAME[name]}</div><div className="xs faint" style={{ marginTop: 2 }}>{line.text}</div></div>
              <Switch label={`Use ${PROVIDER_NAME[name]}`} checked={isOn} disabled={!info.data} onChange={(v) => setSwitch(name, v)} />
            </div>
          );
        })}
      </Card>
      <Card title="API keys and status" icon={<KeyRound size={15} />}>
        <div className="xs faint" style={{ marginBottom: 8 }}>Keys are stored in Windows Credential Manager and never shown again. Only free quotas are used; no payment method is needed. “Remove” deletes a key; the switch above only pauses the provider.</div>
        {info.data && Object.entries(info.data.secrets).map(([name, s]) => (
          <div key={name} className="setting">
            <Dot tone={s.stored ? "ok" : ""} />
            <div className="grow"><div className="name">{s.label}</div><div className="xs faint">{checks[name] ?? (s.stored ? "Key stored" : "No key stored")}</div></div>
            {s.stored && <Button size="sm" variant="ghost" busy={checking === name} onClick={() => checkKey(name)}>Check</Button>}
            <Button size="sm" onClick={() => { if (keyName === name) closeForm(); else { closeForm(); setKeyName(name); } }}>{s.stored ? "Replace" : "Add key"}</Button>
            {s.stored && <Button size="sm" variant="ghost" onClick={() => setRemoving(name)}>Remove</Button>}
          </div>
        ))}
        {removing && info.data?.secrets[removing] && (
          <Modal title={`Remove the ${info.data.secrets[removing].label} key?`} onClose={() => setRemoving(null)}
            actions={<><Button variant="ghost" onClick={() => setRemoving(null)}>Keep the key</Button><Button variant="danger" onClick={removeKey}>Remove key</Button></>}>
            <p className="small">The key is deleted from Windows Credential Manager and cannot be shown again. Requests to this provider stop until you add a new key. To pause a provider without deleting its key, use the switch under Providers in use.</p>
          </Modal>
        )}
        {keyName && (
          <div style={{ marginTop: 14 }} className="stack">
            {isCf && <Field label="Cloudflare Account ID"><input className="input" autoComplete="off" spellCheck={false} autoFocus placeholder="32 characters, shown in the Cloudflare dashboard" value={accountId} onChange={(e) => setAccountId(e.target.value)} /></Field>}
            <Field label={isCf ? "Workers AI API token" : `API key for ${info.data?.secrets[keyName]?.label}`}><input className="input" type="password" autoComplete="off" autoFocus={!isCf} value={keyValue} onChange={(e) => setKeyValue(e.target.value)} onKeyDown={(e) => e.key === "Enter" && saveKey()} /></Field>
            {KEY_HINT[keyName] && <div className="xs faint">{KEY_HINT[keyName]}</div>}
            <div className="row"><Button variant="primary" size="sm" disabled={!ready} onClick={saveKey}>Store key</Button><Button variant="ghost" size="sm" onClick={closeForm}>Cancel</Button></div>
            <div className="xs faint">The key goes straight to Windows Credential Manager. It is not written to any file or log and cannot be shown again. “Check” only verifies the key and the model list; it never runs a model and uses no free quota.</div>
          </div>
        )}
      </Card>

      {info.data?.gates.router9 && info.data.secrets.router9?.stored && <AccountCard acc={info.data.gates.router9} reload={info.reload} />}
      {info.data?.gates.blazeapi && info.data.secrets.blazeapi?.stored && <AccountCard acc={info.data.gates.blazeapi} reload={info.reload} />}
      {info.data?.gates.bazaarlink && info.data.secrets.bazaarlink?.stored && <AccountCard acc={info.data.gates.bazaarlink} reload={info.reload} />}

      <Card title="Gemini billing protection" icon={<ShieldAlert size={15} />}>
        {gate ? (gate.open ? (<>
          <div className="row small"><Badge tone="ok">Gemini enabled</Badge><span className="spacer" /><span className="muted">Project: {gate.project}</span></div>
          <div className="xs faint" style={{ marginTop: 8 }}>You declared that this project has no billing account. The declaration is tied to the stored key (a new key closes it) and expires after 30 days.</div>
          <div className="row" style={{ marginTop: 10 }}><Button size="sm" onClick={async () => { try { await api.closeGate(); info.reload(); } catch (e) { toast("err", e instanceof Error ? e.message : "Could not close the protection"); } }}>Disable Gemini</Button></div>
        </>) : (<>
          <div className="row small"><Badge tone="err">{gate.message}</Badge></div>
          <div className="small" style={{ marginTop: 8 }}>{gateWhy(gate)}</div>
          <div className="xs faint" style={{ marginTop: 8 }}>No request is sent to Google, from any part of the app, even with a valid key stored. Create or choose a Google project <b>without a billing account</b> in AI Studio, store its key above, then declare it here. This app cannot see or change your Google billing.</div>
          <div className="stack" style={{ marginTop: 10 }}>
            <Field label="Google project you verified"><input className="input" value={gateProject} onChange={(e) => setGateProject(e.target.value)} /></Field>
            <Field label={`Type exactly: ${gate.confirm_phrase ?? ""}`}><input className="input" value={gatePhrase} onChange={(e) => setGatePhrase(e.target.value)} /></Field>
            <div className="row"><Button size="sm" variant="primary" disabled={!gate.key_stored || !gateProject.trim() || gatePhrase.trim() !== gate.confirm_phrase}
              onClick={async () => { try { await api.openGate(gateProject, gatePhrase); setGatePhrase(""); info.reload(); toast("ok", "Gemini enabled"); } catch (e) { toast("err", e instanceof Error ? e.message : "Could not enable Gemini"); } }}>Enable Gemini</Button>
              {!gate.key_stored && <span className="xs faint">Store a Gemini key first.</span>}</div>
          </div>
        </>)) : null}
      </Card>

      <Card title="Providers and models" icon={<Boxes size={15} />}>
        <table className="table">
          <thead><tr><th>Model</th><th>Used for</th><th>Status</th></tr></thead>
          <tbody>
            {info.data?.providers.filter((p) => p.kind === "real" || health.data?.allow_mock).map((p) => (
              <tr key={`${p.provider}/${p.model}`}>
                <td><div className="small">{p.model}</div><div className="xs faint" style={{ textTransform: "capitalize" }}>{p.provider}{p.kind === "mock" ? " · fake provider" : ""}</div></td>
                <td className="small muted">{p.stages.join(", ")}</td>
                <td>{p.usable ? <Badge tone="ok">Ready</Badge> : <Badge>{p.reason}</Badge>}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <div className="xs faint" style={{ marginTop: 10 }}>Only providers on the built-in allowlist are ever called. There is no paid fallback.</div>
      </Card>
    </>
  );
}

// ------------------------------------------------------------------ models and agents
function Models() {
  const routing = usePoll(api.routing, 10000, []);
  const r = routing.data;
  return (
    <>
      <AgentsConfig />
      <Card title="How each agent runs" icon={<ServerCog size={15} />}>
        {r?.agents.map((a) => (
          <div key={a.id} className="setting" style={{ alignItems: "flex-start" }}>
            <div className="grow"><div className="name" style={{ textTransform: "capitalize" }}>{a.id}</div><div className="xs faint" style={{ marginTop: 2 }}>{a.responsibility}</div>
              <div className="xs faint" style={{ marginTop: 2 }}>Timeout {a.timeout_s} s · up to {a.max_attempts} attempts · {a.concurrency} at a time{a.quota_ceiling ? ` · max ${Math.round(a.quota_ceiling * 100)}% of the daily quota` : ""}</div></div>
            <Badge tone={a.deterministic ? "" : "info"}>{a.deterministic ? "no model" : a.capability}</Badge>
          </div>
        ))}
        <div className="xs faint" style={{ marginTop: 10 }}>Live status of each agent is shown during a lesson, in the Agent Activity Center. The Context Manager and the Note Applier are deterministic components inside the Writing tasks.</div>
      </Card>
    </>
  );
}

// ------------------------------------------------------------------ usage
function Usage({ go }: { go: Go }) {
  const toast = useToast();
  const info = usePoll(api.providers, 5000, []);
  const [th, setTh] = useState<Partial<Record<"warn" | "discretionary_stop" | "hard_stop", number>>>({});
  const [dash, setDash] = useState("");
  const cf = info.data?.metered?.cloudflare;
  const gate = info.data?.gates?.gemini;
  const f = (n: number) => n.toLocaleString("en-GB");
  return (
    <>
      <UsageDashboard go={go} />
      <Card title="Cloudflare Neurons: reconciliation and thresholds" icon={<Gauge size={15} />}>
        {cf ? (<>
          <div className="row small"><Badge tone={cf.status === "ok" ? "ok" : cf.status === "warning" || cf.status === "discretionary_stopped" ? "warn" : "err"}>{cf.status_label}</Badge>
            <span className="spacer" /><span className="muted tnum">{f(cf.used)} / {f(cf.allocation)} Neurons · {cf.percent}%</span></div>
          <table className="table" style={{ marginTop: 12 }}><tbody>
            <tr><td className="small muted">External baseline (dashboard, not recorded by the app)</td><td className="tnum small">{f(cf.external)}</td></tr>
            {(cf.imported_measured > 0 || cf.imported_estimated > 0) && <tr><td className="small muted">Imported benchmark usage (measured · estimated)</td><td className="tnum small">{f(cf.imported_measured)} · {f(cf.imported_estimated)}</td></tr>}
            <tr><td className="small muted">Rejected requests (consumption unverified)</td><td className="tnum small">{cf.unknown_calls}</td></tr>
            <tr><td className="small muted">Reconciled with the dashboard today</td><td className="small"><Badge tone={cf.reconciled ? "ok" : "warn"}>{cf.reconciled ? "Yes" : "Not reconciled"}</Badge></td></tr>
            <tr><td className="small muted">Last reconciliation</td><td className="small">{cf.last_reconciled_at ? new Date(cf.last_reconciled_at * 1000).toLocaleString("en-GB") : "never"}</td></tr>
            <tr><td className="small muted">Account / plan</td><td className="small">{cf.account_label ?? "none"} · {cf.plan}</td></tr>
          </tbody></table>
          {!cf.reconciled && <div className="callout" style={{ marginTop: 12 }}><span>Not reconciled: this app cannot see Cloudflare usage it did not record. Open the Cloudflare dashboard (Workers AI → Usage), read today’s Neurons (UTC day) and enter it below. Until then the balance may be too optimistic.</span></div>}
          <div className="row" style={{ marginTop: 12, alignItems: "flex-end" }}>
            <Field label="Today’s usage on the Cloudflare dashboard (Neurons)"><input className="input" type="number" min={0} value={dash} onChange={(e) => setDash(e.target.value)} /></Field>
            <Button size="sm" disabled={dash.trim() === "" || Number.isNaN(Number(dash))} onClick={async () => {
              try { const r = await api.setBaseline(Number(dash), "entered in Settings"); setDash(""); info.reload();
                toast(r.dashboard_below_ledger ? "info" : "ok", r.dashboard_below_ledger ? "Dashboard value is below the app’s own record: the app keeps the higher figure" : `Reconciled: ${Math.round(r.external).toLocaleString("en-GB")} Neurons were used outside this app today`); }
              catch (e) { toast("err", e instanceof Error ? e.message : "Could not save the value"); }
            }}>Reconcile</Button>
          </div>
          {!cf.plan_confirmed && <div className="row" style={{ marginTop: 10 }}><Button size="sm" onClick={async () => { try { await api.confirmPlan(true); info.reload(); toast("ok", "Recorded: this account is on the Free plan"); } catch (e) { toast("err", e instanceof Error ? e.message : "Could not record the plan"); } }}>I confirm this account is on the Free plan</Button></div>}
          <div className="label-caps" style={{ marginTop: 20 }}>Warning thresholds (% of the allocation)</div>
          <div className="row" style={{ marginTop: 10, alignItems: "flex-end" }}>
            {([["warn", "Warning"], ["discretionary_stop", "Pause reviews/optional"], ["hard_stop", "Stop all requests"]] as const).map(([k, label]) => (
              <Field key={k} label={label}><input className="input" type="number" min={5} max={95} value={th[k] ?? Math.round(cf.thresholds[k] * 100)} onChange={(e) => setTh((t) => ({ ...t, [k]: Number(e.target.value) }))} /></Field>
            ))}
            <Button size="sm" onClick={async () => {
              try { await api.setThresholds((th.warn ?? cf.thresholds.warn * 100) / 100, (th.discretionary_stop ?? cf.thresholds.discretionary_stop * 100) / 100, (th.hard_stop ?? cf.thresholds.hard_stop * 100) / 100); setTh({}); info.reload(); toast("ok", "Thresholds saved"); }
              catch (e) { toast("err", e instanceof Error ? e.message : "Could not save the thresholds"); }
            }}>Save</Button>
          </div>
          <div className="xs faint" style={{ marginTop: 12 }}>{cf.note} Recording is never stopped: when the safety limit is reached, work stays in the queue as “Waiting for provider quota” and resumes after the reset. Usage by other tools on the same account is not visible here.</div>
        </>) : <div className="small faint">No Cloudflare account is configured yet. Add its key under AI providers.</div>}
      </Card>
      <Card title="Gemini billing protection" icon={<ShieldAlert size={15} />}>
        <div className="row"><Badge tone={gate?.open ? "ok" : "err"}>{gate ? (gate.open ? "Open: Gemini enabled" : "Closed: no request is sent") : "Loading"}</Badge><span className="spacer" /><Button size="sm" onClick={() => go({ name: "settings", section: "providers" })}>Manage</Button></div>
        <div className="xs faint" style={{ marginTop: 8 }}>{gate?.open ? gate.message : `${gate?.message ?? ""}. ${gateWhy(gate)}`}</div>
      </Card>
    </>
  );
}

// ------------------------------------------------------------------ storage and export
function Storage() {
  const health = usePoll(api.health, 15000, []);
  const audit = usePoll(api.dbAudit, 60000, []);
  const a = audit.data;
  const mb = (n: number) => `${(n / 1048576).toFixed(n > 10485760 ? 0 : 1)} MB`;
  return (
    <>
      <Card title="Data location" icon={<HardDrive size={15} />}>
        <div className="kv">
          <span>Data folder</span><span className="selectable" style={{ wordBreak: "break-all" }}>{health.data?.data_dir}</span>
          <span>Database</span><span className="selectable" style={{ wordBreak: "break-all" }}>{health.data?.db_path}</span>
          <span>Database size</span><span>{a ? mb(a.size_bytes) : "…"}</span>
          <span>Mode</span><span>{health.data?.data_mode === "synthetic" ? "Synthetic test data only" : health.data?.data_mode}</span>
        </div>
        <div className="xs faint" style={{ marginTop: 10 }}>Free disk space is not reported by this version.</div>
        <div className="row" style={{ marginTop: 12 }}>{health.data && <Button size="sm" onClick={() => window.ua?.reveal(health.data!.data_dir)}><FolderOpen size={14} />Open data folder</Button>}</div>
      </Card>
      <Card title="Backups" icon={<Database size={15} />}>
        <div className="kv"><span>Automatic backup</span><span>before every database upgrade</span><span>Copies kept</span><span>the latest 10</span><span>Location</span><span className="selectable" style={{ wordBreak: "break-all" }}>{health.data?.data_dir}\backups</span></div>
        <div className="xs faint" style={{ marginTop: 10 }}>There is no scheduled or cloud backup. Copy the data folder to keep your own.</div>
      </Card>
      <Card title="Export" icon={<HardDrive size={15} />}>
        <div className="kv"><span>Format</span><span>Markdown with LaTeX formulas</span><span>Graphs and diagrams</span><span>SVG + PNG fallback</span><span>Photos and assets</span><span>copied next to the file, relative links</span></div>
        <div className="xs faint" style={{ marginTop: 10 }}>Export from My Notes or from a lesson’s notes. You choose the destination each time, and the result is a self-contained folder. There is no automatic export folder setting.</div>
      </Card>
      <Card title="Local data management" icon={<Database size={15} />}>
        <div className="small muted">Deleting a lesson or clearing all data is not implemented in this version. To remove everything, close the app and delete the data folder yourself.</div>
      </Card>
    </>
  );
}

// ------------------------------------------------------------------ diagnostics and about
function About({ backend }: { backend: Backend }) {
  const health = usePoll(api.health, 8000, []);
  const audit = usePoll(api.dbAudit, 60000, []);
  const [restarting, setRestarting] = useState(false);
  const [log, setLog] = useState<string[] | null>(null);
  const a = audit.data;
  const bad = a?.problems?.filter((p) => p.severity !== "info") ?? [];
  return (
    <>
      <Card title="University Agent" icon={<ServerCog size={15} />}>
        <div className="kv">
          <span>Version</span><span>{health.data?.version ?? "…"} (prototype)</span>
          <span>Backend</span><span><span className="row" style={{ gap: 8, justifyContent: "flex-end" }}><Dot tone={backend.status === "ready" ? "ok" : backend.status === "error" ? "err" : "work"} /><span style={{ textTransform: "capitalize" }}>{backend.status}</span> · port {backend.port}</span></span>
          <span>Database</span><span>{a ? (bad.length === 0 && a.problems !== undefined ? <Badge tone="ok">Checked: no problems</Badge> : <Badge tone="warn">{bad.length} to review</Badge>) : "…"}</span>
          <span>Database upgrades applied</span><span>{a?.migrations ? `${a.migrations.applied.length} of ${a.migrations.expected.length}` : "…"}</span>
          <span>Backend started</span><span>{health.data?.started_at ? toDate(health.data.started_at)?.toLocaleString("en-GB") : "…"}</span>
          <span>Language</span><span>English</span>
          {health.data?.allow_mock && <><span>Fake providers</span><span><Badge tone="mock">MOCK enabled</Badge></span></>}
        </div>
        <div className="xs faint" style={{ marginTop: 10 }}>“Last successful startup” is the start time of the running backend; earlier starts are not recorded.</div>
        <div className="row wrap" style={{ marginTop: 14 }}>
          <Button size="sm" busy={restarting} onClick={async () => { setRestarting(true); await window.ua?.restartBackend(); setRestarting(false); }}><RefreshCw size={14} />Restart backend</Button>
          <Button size="sm" onClick={async () => setLog((await window.ua?.backendLog()) ?? [])}>Show backend log</Button>
          {health.data?.docs_dir && <Button size="sm" onClick={() => window.ua?.reveal(health.data!.docs_dir!)}><FolderOpen size={14} />Open documentation folder</Button>}
        </div>
      </Card>
      {bad.length > 0 && <Card title="Database findings">{bad.map((p, i) => <div key={i} className="setting"><Badge tone={p.severity === "error" ? "err" : "warn"}>{p.severity}</Badge><div className="grow small">{p.detail}</div></div>)}</Card>}
      {log && <Modal title="Backend log" onClose={() => setLog(null)} actions={<Button variant="primary" onClick={() => setLog(null)}>Close</Button>}><pre className="preview-text selectable">{log.slice(-120).join("\n") || "The log is empty."}</pre></Modal>}
    </>
  );
}
