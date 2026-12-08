import { useCallback, useEffect, useRef, useState } from "react";
import { AlertTriangle, ArrowUp, Check, Clock, ImagePlus, Loader2, RefreshCw, Trash2, X } from "lucide-react";
import { api, imageUrl } from "./api";
import type { ChatMessage } from "./types";
import { Badge, Button, Modal, Notes, usePoll, useToast } from "./ui";

const PROMPTS = ["Explain the last formula", "Summarise what was just said", "What does the board show?", "Which parts may be on the exam?"];

const STATUS_ICON = { queued: <Clock size={12} />, processing: <Loader2 size={12} className="spin-i" />, waiting: <Clock size={12} />, answered: <Check size={12} />, failed: <AlertTriangle size={12} />, cancelled: <X size={12} /> } as const;

/** Lesson assistant. Messages are tasks of the existing queue (same Orchestrator, quota and gate rules); photos go through the normal photo staging and Vision workflow. */
export function ChatPanel({ sid, onPhotosChanged }: { sid: string; onPhotosChanged: () => void }) {
  const toast = useToast();
  const chat = usePoll(() => api.chat(sid), 1500, [sid]);
  const [text, setText] = useState("");
  const [att, setAtt] = useState<number[]>([]);
  const [sending, setSending] = useState(false);
  const [over, setOver] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const list = useRef<HTMLDivElement>(null);
  const stick = useRef(true);
  const msgs = chat.data?.messages ?? [];

  useEffect(() => { const el = list.current; if (el && stick.current && msgs.length > 0) el.scrollTop = el.scrollHeight; }, [msgs.length, msgs[msgs.length - 1]?.status]);

  const addPaths = useCallback(async (paths: string[]) => {
    for (const p of paths) {
      try { const { id } = await api.addImagePath(sid, p); setAtt((a) => [...a, id]); onPhotosChanged(); }
      catch (e) { toast("err", e instanceof Error ? e.message : "Could not attach the photo"); }
    }
  }, [sid, toast, onPhotosChanged]);
  const addData = async (file: File) => {
    const b64 = await new Promise<string>((res) => { const r = new FileReader(); r.onload = () => res(String(r.result).split(",")[1]); r.readAsDataURL(file); });
    try { const { id } = await api.addImageData(sid, b64, "." + (file.type.split("/")[1] || "png").replace("jpeg", "jpg")); setAtt((a) => [...a, id]); onPhotosChanged(); }
    catch (e) { toast("err", e instanceof Error ? e.message : "Could not attach the image"); }
  };
  const pick = async () => window.ua && addPaths(await window.ua.pickFiles("images"));
  const detach = async (id: number) => {
    setAtt((a) => a.filter((x) => x !== id));
    try { await api.removeImage(id); onPhotosChanged(); }
    catch { toast("info", "That photo was already sent for analysis, so it stays in the lesson photos. It is no longer attached to this message."); }
  };
  const send = async () => {
    const t = text.trim();
    if (!t || sending) return;
    setSending(true);
    try { await api.sendChat(sid, t, att); setText(""); setAtt([]); stick.current = true; chat.reload(); onPhotosChanged(); }
    catch (e) { toast("err", e instanceof Error ? e.message : "The message could not be sent. Your text is kept."); }
    setSending(false);
  };
  const retry = async (m: ChatMessage) => { try { if (m.task_id) await api.retryTask(m.task_id); chat.reload(); } catch (e) { toast("err", e instanceof Error ? e.message : "Could not retry"); } };
  const clear = async () => { setConfirm(false); try { await api.clearChat(sid); setAtt([]); chat.reload(); toast("ok", "Conversation cleared"); } catch (e) { toast("err", e instanceof Error ? e.message : "Could not clear"); } };

  return (
    <div className={`chat ${over ? "over" : ""}`} data-chat
      onDragOver={(e) => { if (e.dataTransfer.types.includes("Files")) { e.preventDefault(); e.stopPropagation(); setOver(true); } }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => { e.preventDefault(); e.stopPropagation(); setOver(false); if (window.ua) addPaths(Array.from(e.dataTransfer.files).map((f) => window.ua!.pathForFile(f)).filter(Boolean)); }}>
      <div className="chat-head"><span>Assistant</span><span className="spacer" />
        {msgs.length > 0 && <Button size="sm" variant="ghost" onClick={() => setConfirm(true)} title="Clear this lesson’s conversation"><Trash2 size={13} />Clear</Button>}</div>
      <div className="chat-list" ref={list} onScroll={(e) => { const el = e.currentTarget; stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 60; }}>
        {chat.error && msgs.length === 0 && <div className="callout err small">The conversation could not be loaded: {chat.error}</div>}
        {msgs.length === 0 && !chat.error && (
          <div className="chat-empty">
            <div className="small muted">Ask about this lecture, or send a photo of the board. Answers use only this lesson’s notes, transcript and analysed photos.</div>
            <div className="row wrap" style={{ gap: 6, marginTop: 10 }}>{PROMPTS.map((p) => <button key={p} className="chip" onClick={() => setText(p)}>{p}</button>)}</div>
          </div>
        )}
        {msgs.map((m) => (
          <div key={m.id} className={`msg ${m.role} enter`}>
            <div className="bubble selectable">
              {m.image_ids.length > 0 && <div className="msg-imgs">{m.image_ids.map((i) => <img key={i} src={imageUrl(i)} alt="Attached photo" />)}</div>}
              {m.role === "assistant" ? <Notes source={m.text} /> : <div style={{ whiteSpace: "pre-wrap" }}>{m.text}</div>}
            </div>
            <div className="msg-meta xs faint">
              {m.role === "user" ? (
                <span className={`mstat ${m.status}`}>{STATUS_ICON[m.status]}{m.status_label}{m.error && m.status !== "answered" ? ` · ${m.error}` : ""}</span>
              ) : <span className="row" style={{ gap: 6 }}>{m.is_mock === 1 && <Badge tone="mock" title="Produced by a test model, not a real provider">Test answer</Badge>}{m.model && !m.is_mock ? m.model : ""}</span>}
              {m.role === "user" && m.status === "failed" && <button className="btn ghost sm" onClick={() => retry(m)}><RefreshCw size={12} />Try again</button>}
            </div>
          </div>
        ))}
      </div>
      <div className="composer">
        {att.length > 0 && (
          <div className="att-row">{att.map((id) => (
            <div className="att enter" key={id}><img src={imageUrl(id)} alt="Attachment preview" /><button aria-label="Remove attachment" onClick={() => detach(id)}><X size={12} /></button></div>
          ))}</div>
        )}
        <div className="comp-box">
          <textarea data-chat-input className="chat-input" rows={1} value={text} placeholder="Ask about the lecture…" aria-label="Message to the assistant" maxLength={4000}
            onChange={(e) => { setText(e.target.value); e.currentTarget.style.height = "auto"; e.currentTarget.style.height = Math.min(120, e.currentTarget.scrollHeight) + "px"; }}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } }}
            onPaste={(e) => { const f = Array.from(e.clipboardData.items).find((i) => i.type.startsWith("image/"))?.getAsFile(); if (f) { e.preventDefault(); e.stopPropagation(); addData(f); } }} />
          <div className="comp-actions">
            <Button variant="ghost" size="icon sm" aria-label="Attach a photo" title="Attach a photo (or drop / paste an image)" onClick={pick}><ImagePlus size={16} /></Button>
            <span className="spacer" />
            <Button variant="primary" size="icon sm" aria-label="Send message" disabled={!text.trim()} busy={sending} onClick={send}><ArrowUp size={16} /></Button>
          </div>
        </div>
        <div className="xs faint comp-hint">Enter to send · Shift+Enter for a new line. Photos are analysed by the Vision Agent first; if no provider or quota is available the message waits and stays visible.</div>
      </div>
      {confirm && <Modal title="Clear the conversation?" onClose={() => setConfirm(false)} actions={<><Button variant="ghost" onClick={() => setConfirm(false)}>Cancel</Button><Button variant="danger" onClick={clear}>Clear</Button></>}>
        <p className="muted" style={{ margin: 0 }}>The messages of this lesson’s assistant are deleted and pending questions are cancelled. Photos you attached stay in the lesson photos, and the notes are not changed.</p></Modal>}
    </div>
  );
}
