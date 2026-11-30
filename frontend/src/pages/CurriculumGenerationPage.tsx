import { Children, isValidElement, useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import axios from "axios";
import { ArrowUpRight, Copy, Download, FileText, History, Image, Library, LoaderCircle, Maximize2, MessageCircle, Minus, Minimize2, Pencil, Plus, Save, Search, Send, Sparkles, Square, Trash2, Upload, X } from "lucide-react";
import { createPortal } from "react-dom";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Link } from "react-router-dom";
import api from "../api/client";
import PortalLayout from "../components/PortalLayout";
import type { CurriculumGeneration, Programme } from "../types";

function getErrorMessage(error: unknown) {
  if (axios.isAxiosError(error)) {
    const detail: unknown = error.response?.data?.detail;
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) {
      const messages = detail
        .map((item) => item && typeof item === "object" && "msg" in item && typeof item.msg === "string" ? item.msg : null)
        .filter((message): message is string => message !== null);
      if (messages.length > 0) return messages.join(" ");
    }
    return "The request could not be completed.";
  }
  if (error instanceof SyntaxError) return "The curriculum editor contains invalid JSON.";
  if (error instanceof Error) return error.message;
  return "The request could not be completed.";
}

function toEditorValue(job: CurriculumGeneration) {
  return job.curriculum ? JSON.stringify(job.curriculum, null, 2) : "";
}

type ChatMessage = {
  role: "user" | "assistant";
  content: string;
  attachments?: string[];
};

type ChatSession = {
  id: string;
  title: string;
  programme_id: string | null;
  updated_at: string;
};

type ChatSessionDetail = ChatSession & {
  messages: ChatMessage[];
};

type ChatStreamEvent = {
  type: "start" | "delta" | "complete" | "error";
  chat_id?: string;
  text?: string;
  detail?: string;
};

function consumeChatStream(
  responseText: string,
  cursor: { position: number },
  buffer: { value: string },
  onEvent: (event: ChatStreamEvent) => void,
  flush = false,
) {
  buffer.value += responseText.slice(cursor.position);
  cursor.position = responseText.length;
  buffer.value = buffer.value.replace(/\r\n/g, "\n");
  let boundary = buffer.value.indexOf("\n\n");
  while (boundary >= 0) {
    const frame = buffer.value.slice(0, boundary);
    buffer.value = buffer.value.slice(boundary + 2);
    const data = frame.split("\n").filter((line) => line.startsWith("data:")).map((line) => line.slice(5).trim()).join("\n");
    if (data) onEvent(JSON.parse(data) as ChatStreamEvent);
    boundary = buffer.value.indexOf("\n\n");
  }
  if (flush && buffer.value.trim()) {
    const data = buffer.value.split("\n").filter((line) => line.startsWith("data:")).map((line) => line.slice(5).trim()).join("\n");
    if (data) onEvent(JSON.parse(data) as ChatStreamEvent);
    buffer.value = "";
  }
}

const CHAT_ATTACHMENT_TYPES = [
  "application/pdf",
  "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  "image/jpeg",
  "image/png",
  "image/webp",
];
const MAX_CHAT_ATTACHMENT_BYTES = 10 * 1024 * 1024;
const MAX_CHAT_TOTAL_ATTACHMENT_BYTES = 20 * 1024 * 1024;
const MAX_CHAT_ATTACHMENTS = 4;

function fileToBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      if (typeof reader.result !== "string") {
        reject(new Error("The selected file could not be read."));
        return;
      }
      resolve(reader.result.slice(reader.result.indexOf(",") + 1));
    };
    reader.onerror = () => reject(reader.error ?? new Error("The selected file could not be read."));
    reader.readAsDataURL(file);
  });
}

const suggestedQuestions = [
  "How do I generate a curriculum?",
  "Show semester-wise subjects.",
  "Explain credit requirements.",
  "Help me understand regulatory guidelines.",
];

export default function CurriculumGenerationPage() {
  const [programmes, setProgrammes] = useState<Programme[]>([]);
  const [programmeId, setProgrammeId] = useState("");
  const [sampleCurriculumFile, setSampleCurriculumFile] = useState<File | null>(null);
  const [sampleCurriculumUrl, setSampleCurriculumUrl] = useState("");
  const [generations, setGenerations] = useState<CurriculumGeneration[]>([]);
  const [selected, setSelected] = useState<CurriculumGeneration | null>(null);
  const [editor, setEditor] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [libraryIds, setLibraryIds] = useState<string[]>([]);
  const [chatMessages, setChatMessages] = useState<ChatMessage[]>([]);
  const [chatInput, setChatInput] = useState("");
  const [chatBusy, setChatBusy] = useState(false);
  const [chatError, setChatError] = useState("");
  const [chatOpen, setChatOpen] = useState(false);
  const [chatFullscreen, setChatFullscreen] = useState(false);
  const [activeChatId, setActiveChatId] = useState<string | null>(null);
  const [recentChats, setRecentChats] = useState<ChatSession[]>([]);
  const [chatHistoryBusy, setChatHistoryBusy] = useState(false);
  const [showRecentChats, setShowRecentChats] = useState(false);
  const [chatAttachments, setChatAttachments] = useState<File[]>([]);
  const [replyDownloadBusy, setReplyDownloadBusy] = useState<string | null>(null);
  const [chatSearch, setChatSearch] = useState("");
  const [editingMessageIndex, setEditingMessageIndex] = useState<number | null>(null);
  const [renamingChatId, setRenamingChatId] = useState<string | null>(null);
  const [chatRenameValue, setChatRenameValue] = useState("");
  const [copiedLabel, setCopiedLabel] = useState("");
  const chatEndRef = useRef<HTMLDivElement>(null);
  const chatFileInputRef = useRef<HTMLInputElement>(null);
  const chatAbortController = useRef<AbortController | null>(null);
  const selectedProgramme = programmes.find((programme) => programme.id === programmeId);

  const loadRecentChats = useCallback(async (search: string) => {
    setChatHistoryBusy(true);
    setChatError("");
    try {
      const { data } = await api.get<ChatSession[]>("/ai-generation/chats", {
        params: search.trim() ? { search: search.trim() } : undefined,
      });
      if (!Array.isArray(data)) throw new Error("Recent chats returned an invalid response.");
      setRecentChats(data);
    } catch (reason) {
      setChatError(getErrorMessage(reason));
    } finally {
      setChatHistoryBusy(false);
    }
  }, []);

  useEffect(() => () => {
    chatAbortController.current?.abort();
  }, []);

  const loadGenerations = useCallback(async (id: string) => {
    if (!id) {
      setGenerations([]);
      setSelected(null);
      setEditor("");
      return;
    }
    const [{ data }, { data: libraryItems }] = await Promise.all([
      api.get<CurriculumGeneration[]>(`/ai-generation/programmes/${id}`),
      api.get<{ generation_job_id: string }[]>("/curricula", { params: { programme_id: id, limit: 100 } }),
    ]);
    setGenerations(data);
    setLibraryIds(libraryItems.map((item) => item.generation_job_id));
    setSelected(data[0] ?? null);
    setEditor(data[0] ? toEditorValue(data[0]) : "");
  }, []);

  useEffect(() => {
    async function loadProgrammes() {
      setLoading(true);
      try {
        const { data } = await api.get<Programme[]>("/programmes", { params: { status: "active", limit: 100 } });
        setProgrammes(data);
        setProgrammeId(data[0]?.id ?? "");
        setError("");
      } catch (reason) {
        setError(getErrorMessage(reason));
      } finally {
        setLoading(false);
      }
    }
    void loadProgrammes();
  }, []);

  useEffect(() => {
    if (!programmeId) return;
    void loadGenerations(programmeId).catch((reason: unknown) => setError(getErrorMessage(reason)));
  }, [loadGenerations, programmeId]);

  useEffect(() => {
    if (!sampleCurriculumFile) {
      setSampleCurriculumUrl("");
      return;
    }

    const url = URL.createObjectURL(sampleCurriculumFile);
    setSampleCurriculumUrl(url);
    return () => URL.revokeObjectURL(url);
  }, [sampleCurriculumFile]);

  function chooseGeneration(job: CurriculumGeneration) {
    setSelected(job);
    setEditor(toEditorValue(job));
    setError("");
  }

  async function generate() {
    if (!programmeId) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const endpoint = `/ai-generation/programmes/${programmeId}`;
      let response;
      if (sampleCurriculumFile) {
        const formData = new FormData();
        formData.append("sample_curriculum", sampleCurriculumFile);
        response = await api.post<CurriculumGeneration>(endpoint, formData);
      } else {
        response = await api.post<CurriculumGeneration>(endpoint);
      }
      const { data } = response;
      setSelected(data);
      setEditor(toEditorValue(data));
      setGenerations((current) => [data, ...current]);
      setNotice("Curriculum draft generated. Review and edit the draft before using it.");
    } catch (reason) {
      setError(getErrorMessage(reason));
    } finally {
      setBusy(false);
    }
  }

  async function saveDraft() {
    if (!selected) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const content: unknown = JSON.parse(editor);
      const { data } = await api.patch<CurriculumGeneration>(`/ai-generation/${selected.id}`, content);
      setSelected(data);
      setEditor(toEditorValue(data));
      setGenerations((current) => current.map((job) => job.id === data.id ? data : job));
      setNotice("Draft saved.");
    } catch (reason) {
      setError(getErrorMessage(reason));
    } finally {
      setBusy(false);
    }

  }

  async function addToLibrary() {
    if (!selected) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await api.post("/curricula", { generation_job_id: selected.id });
      setLibraryIds((current) => [...current, selected.id]);
      setNotice("Curriculum draft added to the library. You can create new versions, export documents, and publish it there.");
    } catch (reason) {
      setError(getErrorMessage(reason));
    } finally {
      setBusy(false);
    }
  }

  async function requestChatReply(messages: ChatMessage[], attachments: File[]) {
    setChatError("");
    setChatBusy(true);
    const controller = new AbortController();
    chatAbortController.current = controller;
    const cursor = { position: 0 };
    const buffer = { value: "" };
    let streamError = "";
    let streamCompleted = false;
    const handleEvent = (event: ChatStreamEvent) => {
      if (event.type === "start" && event.chat_id) setActiveChatId(event.chat_id);
      if (event.type === "delta" && typeof event.text === "string") {
        setChatMessages((current) => {
          const last = current[current.length - 1];
          if (last?.role !== "assistant") return current;
          return [...current.slice(0, -1), { ...last, content: last.content + event.text }];
        });
      }
      if (event.type === "complete") {
        streamCompleted = true;
      }
      if (event.type === "error") streamError = event.detail || "The assistant could not complete the response.";
    };

    try {
      const encodedAttachments = await Promise.all(attachments.map(async (file) => ({
        name: file.name,
        mime_type: file.type,
        data: await fileToBase64(file),
      })));
      const { data } = await api.post<string>("/ai-generation/chat/stream", {
        messages: messages.map(({ role, content, attachments: names }) => ({
          role,
          content,
          attachments: names ?? [],
        })),
        attachments: encodedAttachments,
        ...(activeChatId ? { chat_id: activeChatId } : {}),
        ...(selectedProgramme ? { programme_id: selectedProgramme.id } : {}),
      }, {
        signal: controller.signal,
        responseType: "text",
        onDownloadProgress: (progress) => {
          const request = progress.event?.target;
          if (!(request instanceof XMLHttpRequest)) return;
          try {
            consumeChatStream(request.responseText, cursor, buffer, handleEvent);
          } catch {
            streamError = "The assistant returned an invalid streaming response.";
          }
        },
      });
      if (typeof data === "string") consumeChatStream(data, cursor, buffer, handleEvent, true);
      if (streamError) throw new Error(streamError);
      if (!streamCompleted) throw new Error("The assistant response ended unexpectedly.");
      void loadRecentChats(chatSearch);
    } catch (reason) {
      const stopped = axios.isCancel(reason) || (axios.isAxiosError(reason) && reason.code === "ERR_CANCELED");
      setChatError(stopped ? "Response generation stopped." : getErrorMessage(reason));
    } finally {
      chatAbortController.current = null;
      setChatBusy(false);
      setChatMessages((current) => {
        const last = current[current.length - 1];
        return last?.role === "assistant" && !last.content.trim()
          ? current.slice(0, -1)
          : current;
      });
    }
  }

  async function sendChatMessage(message: string, attachments: File[] = []) {
    const content = message.trim();
    if ((!content && attachments.length === 0) || chatBusy) return;

    const baseMessages = editingMessageIndex === null
      ? chatMessages
      : chatMessages.slice(0, editingMessageIndex);
    const userMessage: ChatMessage = {
      role: "user",
      content: content || "Please review the attached file(s).",
      ...(attachments.length ? { attachments: attachments.map((file) => file.name) } : {}),
    };
    const nextMessages = [...baseMessages, userMessage].slice(-40);
    setChatMessages([...nextMessages, { role: "assistant", content: "" }]);
    setChatInput("");
    setChatAttachments([]);
    setEditingMessageIndex(null);
    await requestChatReply(nextMessages, attachments);
  }

  function regenerateLastReply() {
    if (chatBusy || chatMessages.length < 2) return;
    const last = chatMessages[chatMessages.length - 1];
    const messagesToResend = last.role === "assistant" ? chatMessages.slice(0, -1) : chatMessages;
    const latestUserMessage = messagesToResend[messagesToResend.length - 1];
    if (latestUserMessage?.role !== "user" || latestUserMessage.attachments?.length) return;
    setChatMessages([...messagesToResend, { role: "assistant", content: "" }]);
    void requestChatReply(messagesToResend, []);
  }

  function startNewChat() {
    chatAbortController.current?.abort();
    setActiveChatId(null);
    setChatMessages([]);
    setChatAttachments([]);
    setChatInput("");
    setEditingMessageIndex(null);
    setChatError("");
    setShowRecentChats(false);
  }

  async function openRecentChat(chatId: string) {
    setChatHistoryBusy(true);
    setChatError("");
    try {
      const { data } = await api.get<ChatSessionDetail>(`/ai-generation/chats/${chatId}`);
      if (!Array.isArray(data.messages)) throw new Error("This chat returned an invalid response.");
      setActiveChatId(data.id);
      setChatMessages(data.messages);
      setChatAttachments([]);
      setChatInput("");
      setEditingMessageIndex(null);
      if (data.programme_id && programmes.some((programme) => programme.id === data.programme_id)) {
        setProgrammeId(data.programme_id);
      }
      setShowRecentChats(false);
    } catch (reason) {
      setChatError(getErrorMessage(reason));
    } finally {
      setChatHistoryBusy(false);
    }
  }

  async function renameRecentChat(chatId: string) {
    const title = chatRenameValue.trim();
    if (!title) {
      setChatError("A chat title cannot be empty.");
      return;
    }
    try {
      const { data } = await api.patch<ChatSession>(`/ai-generation/chats/${chatId}`, { title });
      setRecentChats((current) => current.map((chat) => chat.id === chatId ? data : chat));
      setRenamingChatId(null);
      setChatRenameValue("");
      setChatError("");
    } catch (reason) {
      setChatError(getErrorMessage(reason));
    }
  }

  async function deleteRecentChat(chatId: string) {
    if (!window.confirm("Delete this conversation? This cannot be undone.")) return;
    try {
      await api.delete(`/ai-generation/chats/${chatId}`);
      setRecentChats((current) => current.filter((chat) => chat.id !== chatId));
      if (activeChatId === chatId) {
        setActiveChatId(null);
        setChatMessages([]);
        setChatInput("");
      }
      setChatError("");
    } catch (reason) {
      setChatError(getErrorMessage(reason));
    }
  }

  async function copyText(content: string, label: string) {
    try {
      await navigator.clipboard.writeText(content);
      setChatError("");
      setCopiedLabel(label);
      window.setTimeout(() => setCopiedLabel((current) => current === label ? "" : current), 1500);
    } catch (reason) {
      setChatError(getErrorMessage(reason));
    }
  }

  function editUserMessage(index: number) {
    const message = chatMessages[index];
    if (message?.role !== "user" || message.attachments?.length) return;
    setEditingMessageIndex(index);
    setChatInput(message.content);
    setChatError("");
  }

  async function downloadChatReply(content: string, format: "pdf" | "docx", key: string) {
    const downloadKey = `${key}-${format}`;
    setReplyDownloadBusy(downloadKey);
    setChatError("");
    try {
      const { data } = await api.post<Blob>(
        "/ai-generation/chat/export",
        { content },
        { params: { format }, responseType: "blob" },
      );
      const url = URL.createObjectURL(data);
      const link = document.createElement("a");
      link.href = url;
      link.download = `curriculum-ai-reply.${format}`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (reason) {
      setChatError(getErrorMessage(reason));
    } finally {
      setReplyDownloadBusy(null);
    }
  }

  useEffect(() => {
    if (!chatOpen) return;
    const timer = window.setTimeout(() => void loadRecentChats(chatSearch), showRecentChats ? 250 : 0);
    return () => window.clearTimeout(timer);
  }, [chatOpen, chatSearch, showRecentChats, loadRecentChats]);

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }, [chatMessages, chatBusy, chatOpen]);

  return <PortalLayout role="admin">
    <div className="flex flex-col justify-between gap-5 sm:flex-row sm:items-end">
      <div>
        <p className="text-sm font-medium text-navy">PHASE 5 · AI-ASSISTED DRAFTING</p>
        <h1 className="mt-2 text-[30px] font-bold tracking-tight text-ink">Curriculum generation</h1>
        <p className="mt-2 max-w-3xl text-sm leading-6 text-slate-500">Generate a structured programme draft for Admin review and editing.</p>
      </div>
      <Link to="/admin/programmes" className="inline-flex items-center gap-2 text-sm font-semibold text-navy hover:underline">Programme management <ArrowUpRight size={16} /></Link>
    </div>
    {notice && <div role="status" className="mt-5 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-800">{notice}</div>}
    {error && <div role="alert" className="mt-5 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700">{error}</div>}

    <section className="mt-7 rounded-2xl border border-slate-200 bg-white p-5 shadow-card sm:p-6">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-end">
        <label className="flex-1 text-sm font-medium text-slate-700">Active programme
          <select className="form-input mt-2" value={programmeId} disabled={loading || busy} onChange={(event) => setProgrammeId(event.target.value)}>
            <option value="">Select a programme</option>
            {programmes.map((programme) => <option key={programme.id} value={programme.id}>{programme.university_name} · {programme.name} · {programme.academic_year}</option>)}
          </select>
        </label>
        <button onClick={() => void generate()} disabled={!programmeId || busy || loading} className="inline-flex items-center justify-center gap-2 rounded-xl bg-navy px-4 py-2.5 text-sm font-semibold text-white hover:bg-[#102f5e] disabled:cursor-not-allowed disabled:opacity-50">
          {busy ? <LoaderCircle className="animate-spin" size={16} /> : <Sparkles size={16} />}
          Generate complete draft
        </button>
      </div>
      {!loading && programmes.length === 0 && <p className="mt-4 text-sm text-slate-500">Create an active programme before generating a curriculum.</p>}

    </section>

    <section className="mt-5 rounded-2xl border border-slate-200 bg-white p-5 shadow-card sm:p-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 className="text-base font-bold text-ink">Sample Curriculum</h2>
          <p className="mt-1 text-sm text-slate-500">Upload a curriculum PDF for the AI to use as a structure and presentation reference.</p>
        </div>
        <label className="inline-flex cursor-pointer items-center gap-2 rounded-xl border border-slate-200 bg-white px-4 py-2.5 text-sm font-semibold text-slate-700 hover:bg-slate-50">
          <Upload size={16} />
          {sampleCurriculumFile ? "Choose another PDF" : "Upload sample curriculum"}
          <input
            type="file"
            accept=".pdf,application/pdf"
            className="sr-only"
            onChange={(event) => {
              const file = event.target.files?.[0];
              if (!file) return;
              if (file.type !== "application/pdf" && !file.name.toLowerCase().endsWith(".pdf")) {
                setError("Choose a PDF file for the sample curriculum.");
                event.target.value = "";
                return;
              }
              setError("");
              setSampleCurriculumFile(file);
            }}
          />
        </label>
      </div>
      <p className="mt-3 text-xs text-slate-500">The selected PDF is sent to the AI only when you generate. Its text is used as a structure reference; Course Library remains authoritative for course names, semesters, and credits. The PDF is not stored by this app.</p>
      {sampleCurriculumFile && sampleCurriculumUrl && <div className="mt-4 overflow-hidden rounded-xl border border-slate-200">
        <div className="flex items-center justify-between gap-3 border-b border-slate-200 bg-slate-50 px-4 py-2.5">
          <p className="truncate text-sm font-medium text-slate-700">{sampleCurriculumFile.name}</p>
          <button type="button" onClick={() => setSampleCurriculumFile(null)} aria-label="Remove sample curriculum" className="shrink-0 rounded-lg p-1.5 text-slate-500 hover:bg-slate-200 hover:text-slate-800">
            <X size={16} />
          </button>
        </div>
        <iframe title="Sample curriculum PDF preview" src={sampleCurriculumUrl} className="h-[70vh] min-h-[480px] w-full" />
      </div>}
    </section>

    {generations.length > 0 && <div className="mt-6 flex flex-wrap gap-2" aria-label="Generation history">
      {generations.map((job) => <button key={job.id} onClick={() => chooseGeneration(job)} className={`rounded-lg border px-3 py-2 text-xs font-semibold ${selected?.id === job.id ? "border-blue-200 bg-blue-50 text-navy" : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50"}`}>
        {new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(new Date(job.created_at))} · {job.status}
      </button>)}
    </div>}

    {selected && <section className="mt-5 rounded-2xl border border-slate-200 bg-white p-5 shadow-card sm:p-6">
      <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-start">
        <div><h2 className="text-base font-bold text-ink">Structured curriculum draft</h2><p className="mt-1 text-xs text-slate-500">Model {selected.model} · status {selected.status} · last updated {new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(new Date(selected.updated_at))}</p></div>
        {selected.status === "completed" && <div className="flex flex-wrap gap-2"><button onClick={() => void saveDraft()} disabled={busy} className="inline-flex items-center justify-center gap-2 rounded-xl border border-slate-200 px-3 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50"><Save size={16} />Save edited draft</button><button onClick={() => void addToLibrary()} disabled={busy || libraryIds.includes(selected.id)} className="inline-flex items-center justify-center gap-2 rounded-xl bg-navy px-3 py-2 text-sm font-semibold text-white hover:bg-[#102f5e] disabled:opacity-50"><Library size={16} />{libraryIds.includes(selected.id) ? "In curriculum library" : "Add to library"}</button></div>}
      </div>
      {selected.failure_reason && <p role="alert" className="mt-4 rounded-lg bg-rose-50 p-3 text-sm text-rose-700">{selected.failure_reason}</p>}
      {selected.curriculum && <div className="mt-5">
        <label className="text-sm font-semibold text-slate-700">Editable curriculum JSON
          <textarea className="form-input mt-2 min-h-[620px] font-mono text-xs leading-5" spellCheck={false} value={editor} onChange={(event) => setEditor(event.target.value)} />
        </label>
      </div>}
    </section>}

    {createPortal(<div className={chatFullscreen ? "fixed inset-0 z-[100] h-[100dvh] w-screen" : "fixed bottom-4 right-4 z-40 sm:bottom-6 sm:right-6"}>
      {chatOpen ? <section
        role="dialog"
        aria-labelledby="curriculum-assistant-heading"
        className={chatFullscreen
          ? "flex h-[100dvh] w-full flex-col overflow-hidden bg-white"
          : "flex h-[min(740px,calc(100dvh-2rem))] w-[calc(100vw-2rem)] max-w-[480px] flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl"}
      >
        <header className="flex shrink-0 items-center justify-between gap-3 bg-navy px-4 py-3.5 text-white sm:px-5">
          <div className="flex min-w-0 items-center gap-3">
            <div className="grid h-9 w-9 shrink-0 place-items-center rounded-xl bg-white/15"><MessageCircle size={19} /></div>
            <div className="min-w-0">
              <h2 id="curriculum-assistant-heading" className="truncate text-sm font-bold sm:text-base">Curriculum AI Assistant</h2>
              <p className="mt-0.5 text-[11px] text-blue-100">Ask any question or get curriculum help</p>
            </div>
          </div>
          <div className="flex shrink-0 items-center gap-1">
            <button type="button" onClick={() => setShowRecentChats(true)} aria-label="Recent chats" title="Recent chats" className="rounded-lg p-2 text-blue-100 hover:bg-white/15 hover:text-white"><History size={17} /></button>
            <button type="button" onClick={startNewChat} disabled={chatBusy} aria-label="New chat" title="New chat" className="rounded-lg p-2 text-blue-100 hover:bg-white/15 hover:text-white disabled:opacity-50"><Plus size={18} /></button>
            <button type="button" onClick={() => setChatFullscreen((fullscreen) => !fullscreen)} aria-label={chatFullscreen ? "Exit full screen" : "Expand to full screen"} title={chatFullscreen ? "Exit full screen" : "Expand to full screen"} className="rounded-lg p-2 text-blue-100 hover:bg-white/15 hover:text-white">
              {chatFullscreen ? <Minimize2 size={18} /> : <Maximize2 size={18} />}
            </button>
            <button type="button" onClick={() => setChatOpen(false)} aria-label="Minimize chatbot" title="Minimize" className="rounded-lg p-2 text-blue-100 hover:bg-white/15 hover:text-white"><Minus size={18} /></button>
            <button type="button" onClick={() => setChatOpen(false)} aria-label="Close chatbot" title="Close" className="rounded-lg p-2 text-blue-100 hover:bg-white/15 hover:text-white"><X size={18} /></button>
          </div>
        </header>
        <div className="flex min-h-0 flex-1 flex-col p-3 sm:p-4">
          {showRecentChats ? <div className="min-h-0 flex-1 overflow-y-auto rounded-xl bg-slate-50 p-3 sm:p-4">
            <div className="mb-3 flex items-center justify-between gap-2">
              <h3 className="text-sm font-bold text-ink">Recent chats</h3>
              <button type="button" onClick={() => setShowRecentChats(false)} className="text-xs font-semibold text-navy hover:underline">Back to chat</button>
            </div>
            <label className="relative mb-3 block">
              <Search size={15} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
              <input
                className="form-input pl-9"
                aria-label="Search conversations"
                placeholder="Search conversations"
                value={chatSearch}
                onChange={(event) => setChatSearch(event.target.value)}
              />
            </label>
            {chatHistoryBusy && <p className="py-4 text-center text-sm text-slate-500">Loading chats…</p>}
            {!chatHistoryBusy && recentChats.length === 0 && <p className="py-6 text-center text-sm text-slate-500">{chatSearch ? "No matching conversations." : "Your conversations will appear here."}</p>}
            <div className="space-y-2">
              {recentChats.map((chat) => <div key={chat.id} className="rounded-xl border border-slate-200 bg-white p-3">
                {renamingChatId === chat.id ? <form className="flex gap-2" onSubmit={(event) => { event.preventDefault(); void renameRecentChat(chat.id); }}>
                  <input className="form-input min-w-0 flex-1 text-sm" aria-label="New conversation title" maxLength={120} value={chatRenameValue} onChange={(event) => setChatRenameValue(event.target.value)} />
                  <button type="submit" className="rounded-lg bg-navy px-3 text-xs font-semibold text-white">Save</button>
                  <button type="button" onClick={() => setRenamingChatId(null)} className="rounded-lg border border-slate-200 px-2 text-xs text-slate-600">Cancel</button>
                </form> : <div className="flex items-start gap-2">
                  <button type="button" onClick={() => void openRecentChat(chat.id)} className="min-w-0 flex-1 text-left hover:text-navy">
                    <span className="block truncate text-sm font-medium text-slate-800">{chat.title}</span>
                    <span className="mt-1 block text-xs text-slate-500">{new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(new Date(chat.updated_at))}</span>
                  </button>
                  <button type="button" onClick={() => { setRenamingChatId(chat.id); setChatRenameValue(chat.title); }} aria-label={`Rename ${chat.title}`} title="Rename" className="rounded-lg p-1.5 text-slate-500 hover:bg-slate-100 hover:text-navy"><Pencil size={14} /></button>
                  <button type="button" onClick={() => void deleteRecentChat(chat.id)} aria-label={`Delete ${chat.title}`} title="Delete" className="rounded-lg p-1.5 text-slate-500 hover:bg-rose-50 hover:text-rose-700"><Trash2 size={14} /></button>
                </div>}
              </div>)}
            </div>
          </div> : <>
          <div className="min-h-0 flex-1 space-y-3 overflow-y-auto rounded-xl bg-slate-50 p-3 sm:p-4" aria-live="polite">
            {chatMessages.length === 0 && <div className="flex gap-2.5">
              <span className="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-blue-100 text-navy"><Sparkles size={16} /></span>
              <p className="max-w-[85%] rounded-2xl rounded-tl-sm bg-white px-3.5 py-3 text-sm leading-6 text-slate-700 shadow-sm">
                Hello! I&apos;m your AI Assistant. Ask me anything, or get help with curriculum design!
              </p>
            </div>}
            {chatMessages.map((message, index) => <div key={`${index}-${message.role}`} className={`flex gap-2.5 ${message.role === "user" ? "justify-end" : ""}`}>
              {message.role === "assistant" && <span className="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-blue-100 text-navy"><Sparkles size={16} /></span>}
              <div className={`max-w-[90%] break-words rounded-2xl px-3.5 py-3 text-sm leading-6 ${message.role === "user" ? "rounded-tr-sm bg-navy text-white" : "rounded-tl-sm bg-white text-slate-700 shadow-sm"}`}>
                {message.role === "assistant" ? <div className="chat-markdown">
                  <ReactMarkdown
                    remarkPlugins={[remarkGfm]}
                    components={{
                      a({ href, children }) {
                        return <a href={href} target="_blank" rel="noopener noreferrer" className="font-medium text-blue-700 underline">{children}</a>;
                      },
                      code({ children }) {
                        return <code className="rounded bg-slate-100 px-1 py-0.5 font-mono text-[0.9em]">{children}</code>;
                      },
                      pre({ children }) {
                        const codeNode = Children.toArray(children)[0];
                        const codeProps = isValidElement<{ children?: ReactNode; className?: string }>(codeNode)
                          ? codeNode.props
                          : undefined;
                        const codeText = Children.toArray(codeProps?.children)
                          .map((part) => typeof part === "string" ? part : "")
                          .join("")
                          .replace(/\n$/, "");
                        const language = codeProps?.className?.replace("language-", "") || "code";
                        const codeLabel = `code-${index}`;
                        return <div className="my-2 overflow-hidden rounded-lg border border-slate-200 bg-slate-950 text-slate-100">
                          <div className="flex items-center justify-between border-b border-white/10 px-3 py-1.5 text-[11px] text-slate-300">
                            <span>{language}</span>
                            <button type="button" onClick={() => void copyText(codeText, codeLabel)} className="inline-flex items-center gap-1 hover:text-white">
                              <Copy size={12} />{copiedLabel === codeLabel ? "Copied" : "Copy"}
                            </button>
                          </div>
                          <pre className="overflow-x-auto p-3 text-xs leading-5"><code className="font-mono">{codeText}</code></pre>
                        </div>;
                      },
                    }}
                  >
                    {message.content}
                  </ReactMarkdown>
                </div> : <p className="whitespace-pre-wrap">{message.content}</p>}
                {message.attachments?.map((name) => <p key={name} className="mt-1 flex items-center gap-1.5 text-xs opacity-80"><FileText size={13} />{name}</p>)}
                {message.role === "assistant" && message.content.trim() && <div className="mt-2 flex flex-wrap gap-2">
                  <button type="button" onClick={() => void copyText(message.content, `message-${index}`)} className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2 py-1 text-[11px] font-medium text-slate-600 hover:bg-slate-50">
                    <Copy size={12} />{copiedLabel === `message-${index}` ? "Copied" : "Copy"}
                  </button>
                  {index === chatMessages.length - 1 && chatMessages[index - 1]?.role === "user" && !chatMessages[index - 1]?.attachments?.length && <button type="button" disabled={chatBusy} onClick={regenerateLastReply} className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2 py-1 text-[11px] font-medium text-slate-600 hover:bg-slate-50 disabled:opacity-50">
                    <Sparkles size={12} />Regenerate
                  </button>}
                  {(["pdf", "docx"] as const).map((format) => {
                    const downloadKey = `${index}-${format}`;
                    return <button
                      key={format}
                      type="button"
                      disabled={replyDownloadBusy !== null}
                      onClick={() => void downloadChatReply(message.content, format, String(index))}
                      aria-label={`Download reply as ${format === "pdf" ? "PDF" : "Word document"}`}
                      className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2 py-1 text-[11px] font-medium text-slate-600 hover:bg-slate-50 disabled:opacity-50"
                    >
                      {replyDownloadBusy === downloadKey ? <LoaderCircle size={12} className="animate-spin" /> : <Download size={12} />}
                      {format === "pdf" ? "PDF" : "Word"}
                    </button>;
                  })}
                </div>}
                {message.role === "user" && !message.attachments?.length && <button type="button" disabled={chatBusy} onClick={() => editUserMessage(index)} className="mt-1 inline-flex items-center gap-1 rounded-lg px-2 py-1 text-[11px] font-medium text-white/70 hover:bg-white/10 hover:text-white disabled:opacity-50">
                  <Pencil size={12} />Edit
                </button>}
              </div>
            </div>)}
            {chatBusy && <div className="flex items-center gap-2 text-sm text-slate-500"><LoaderCircle className="animate-spin" size={16} />Thinking…</div>}
            <div ref={chatEndRef} />
          </div>
          {chatMessages.length === 0 && <div className="mt-3 flex flex-wrap gap-2">
            {suggestedQuestions.map((question) => <button key={question} type="button" disabled={chatBusy} onClick={() => void sendChatMessage(question)} className="rounded-full border border-slate-200 bg-white px-3 py-1.5 text-left text-xs font-medium text-slate-600 hover:border-blue-200 hover:bg-blue-50 hover:text-navy disabled:opacity-50">{question}</button>)}
          </div>}
          {chatError && <p role="alert" className="mt-2 text-xs text-rose-700">{chatError}</p>}
          {editingMessageIndex !== null && <div className="mt-3 flex items-center justify-between rounded-lg bg-blue-50 px-3 py-2 text-xs text-blue-900">
            <span>Editing a previous message. Newer messages will be replaced.</span>
            <button type="button" onClick={() => { setEditingMessageIndex(null); setChatInput(""); }} className="font-semibold hover:underline">Cancel</button>
          </div>}
          {chatAttachments.length > 0 && <div className="mt-3 flex shrink-0 flex-wrap gap-2" aria-label="Files to attach">
            {chatAttachments.map((file, index) => <span key={`${file.name}-${index}`} className="inline-flex max-w-full items-center gap-1.5 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs text-slate-700">
              {file.type.startsWith("image/") ? <Image size={14} /> : <FileText size={14} />}
              <span className="max-w-[220px] truncate">{file.name}</span>
              <button type="button" onClick={() => setChatAttachments((current) => current.filter((_, fileIndex) => fileIndex !== index))} aria-label={`Remove ${file.name}`} className="rounded p-0.5 text-slate-500 hover:bg-slate-200"><X size={13} /></button>
            </span>)}
          </div>}
          <form className="mt-3 flex shrink-0 gap-2" onSubmit={(event) => { event.preventDefault(); void sendChatMessage(chatInput, chatAttachments); }}>
            <input
              ref={chatFileInputRef}
              type="file"
              multiple
              accept=".pdf,.docx,.jpg,.jpeg,.png,.webp,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document,image/jpeg,image/png,image/webp"
              className="sr-only"
              aria-label="Choose files or images"
              onChange={(event) => {
                const selectedFiles = Array.from(event.currentTarget.files ?? []);
                event.currentTarget.value = "";
                const validFiles = selectedFiles.filter((file) => CHAT_ATTACHMENT_TYPES.includes(file.type));
                const emptyFile = selectedFiles.find((file) => file.size === 0);
                const oversizedFile = selectedFiles.find((file) => file.size > MAX_CHAT_ATTACHMENT_BYTES);
                if (validFiles.length !== selectedFiles.length) {
                  setChatError("Attach PDF, DOCX, JPG, PNG, or WEBP files only.");
                } else if (emptyFile) {
                  setChatError(`${emptyFile.name} is empty.`);
                } else if (oversizedFile) {
                  setChatError(`${oversizedFile.name} exceeds the 10 MB per-file limit.`);
                } else if (chatAttachments.length + selectedFiles.length > MAX_CHAT_ATTACHMENTS) {
                  setChatError(`Attach up to ${MAX_CHAT_ATTACHMENTS} files per message.`);
                } else if ([...chatAttachments, ...selectedFiles].reduce((total, file) => total + file.size, 0) > MAX_CHAT_TOTAL_ATTACHMENT_BYTES) {
                  setChatError("The combined attachment size must be no larger than 20 MB.");
                } else {
                  setChatAttachments((current) => [...current, ...selectedFiles]);
                  setChatError("");
                }
              }}
            />
            <button type="button" onClick={() => chatFileInputRef.current?.click()} disabled={chatBusy || chatAttachments.length >= MAX_CHAT_ATTACHMENTS} aria-label="Attach files or images" title="Attach files or images" className="inline-flex h-12 w-12 shrink-0 items-center justify-center rounded-xl border border-slate-200 text-slate-600 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50">
              <Plus size={20} />
            </button>
            <input
              className="form-input min-w-0 flex-1"
              aria-label="Message the curriculum assistant"
              placeholder="Ask a question…"
              value={chatInput}
              maxLength={2000}
              onChange={(event) => setChatInput(event.target.value)}
              disabled={chatBusy}
            />
            <button type="submit" disabled={(!chatInput.trim() && chatAttachments.length === 0) || chatBusy} className="inline-flex shrink-0 items-center justify-center gap-2 rounded-xl bg-navy px-3.5 py-2.5 text-sm font-semibold text-white hover:bg-[#102f5e] disabled:cursor-not-allowed disabled:opacity-50" aria-label="Send message">
              <Send size={16} /><span className="hidden sm:inline">Send</span>
            </button>
            {chatBusy && <button type="button" onClick={() => chatAbortController.current?.abort()} className="inline-flex shrink-0 items-center justify-center gap-2 rounded-xl border border-rose-200 bg-white px-3 py-2.5 text-sm font-semibold text-rose-700 hover:bg-rose-50" aria-label="Stop generating" title="Stop generating">
              <Square size={15} /><span className="hidden sm:inline">Stop</span>
            </button>}
          </form>
          <p className="mt-2 shrink-0 text-[11px] text-slate-400">Attach up to 4 PDFs, Word documents, or images (10 MB each).</p>
          </>}
        </div>
      </section> : <button
        type="button"
        onClick={() => {
          setChatFullscreen(true);
          setChatOpen(true);
        }}
        aria-label="Open Curriculum AI Assistant"
        title="Curriculum AI Assistant"
        className="grid h-14 w-14 place-items-center rounded-full bg-navy text-white shadow-lg transition hover:-translate-y-0.5 hover:bg-[#102f5e] hover:shadow-xl focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-navy sm:h-16 sm:w-16"
      >
        <MessageCircle size={27} />
      </button>}
    </div>, document.body)}
  </PortalLayout>;
}
