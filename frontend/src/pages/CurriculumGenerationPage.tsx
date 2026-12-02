import { Children, isValidElement, useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import axios from "axios";
import { ArrowUpRight, Copy, Download, FileText, GraduationCap, History, Image, Library, LoaderCircle, MessageCircle, Pencil, Plus, Search, Send, Sparkles, Square, Trash2, Upload, X } from "lucide-react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Link } from "react-router-dom";
import api from "../api/client";
import CurriculumGenerationDialog from "../components/CurriculumGenerationDialog";
import PortalLayout from "../components/PortalLayout";
import type { Programme } from "../types";

function getErrorMessage(error: unknown) {
  if (axios.isAxiosError(error)) {
    const response = error.response;
    const responseData: unknown = response?.data;
    const detail: unknown = responseData && typeof responseData === "object" && "detail" in responseData
      ? responseData.detail
      : undefined;
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) {
      const messages = detail
        .map((item) => item && typeof item === "object" && "msg" in item && typeof item.msg === "string" ? item.msg : null)
        .filter((message): message is string => message !== null);
      if (messages.length > 0) return messages.join(" ");
    }
    if (response) return `The server returned HTTP ${response.status} while processing the request.`;
    if (error.code === "ERR_NETWORK") return "The backend could not be reached. Check that the API server is running.";
    if (error.code === "ECONNABORTED") return "The request timed out. Please try again.";
    return error.message || "The request could not be completed.";
  }
  if (error instanceof SyntaxError) return "The assistant returned an invalid response.";
  if (error instanceof Error) return error.message;
  return "The request could not be completed.";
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

const chatStarterPrompts = [
  { title: "Generate a new curriculum", prompt: "Help me generate a new curriculum for my programme.", icon: FileText },
  { title: "Analyse an uploaded sample curriculum", prompt: "Analyse the sample curriculum I have uploaded.", icon: Upload },
  { title: "Verify UGC credit requirements", prompt: "Help me verify the UGC credit requirements for my programme.", icon: Library },
  { title: "Find university syllabus references", prompt: "Help me find syllabus references for my programme.", icon: Search },
  { title: "Generate course outcomes", prompt: "Help me generate course outcomes for my curriculum.", icon: Sparkles },
  { title: "Compare subjects across universities", prompt: "Help me compare these subjects across universities.", icon: Copy },
];

export default function CurriculumGenerationPage() {
  const [programmes, setProgrammes] = useState<Programme[]>([]);
  const [programmeId, setProgrammeId] = useState("");
  const [showCurriculumGenerator, setShowCurriculumGenerator] = useState(false);
  const [chatMessages, setChatMessages] = useState<ChatMessage[]>([]);
  const [chatInput, setChatInput] = useState("");
  const [chatBusy, setChatBusy] = useState(false);
  const [chatError, setChatError] = useState("");
  const chatFullscreen = true;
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
  const chatInputRef = useRef<HTMLTextAreaElement>(null);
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

  useEffect(() => {
    async function loadProgrammes() {
      try {
        const { data } = await api.get<Programme[]>("/programmes", { params: { status: "active", limit: 100 } });
        setProgrammes(data);
        setProgrammeId(data[0]?.id ?? "");
      } catch (reason) {
        setChatError(getErrorMessage(reason));
      }
    }
    void loadProgrammes();
  }, []);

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

  function addChatAttachments(files: File[]) {
    if (files.length === 0) return;
    const validFiles = files.filter((file) => CHAT_ATTACHMENT_TYPES.includes(file.type));
    const emptyFile = files.find((file) => file.size === 0);
    const oversizedFile = files.find((file) => file.size > MAX_CHAT_ATTACHMENT_BYTES);
    if (validFiles.length !== files.length) {
      setChatError("Attach PDF, DOCX, JPG, PNG, or WEBP files only.");
    } else if (emptyFile) {
      setChatError(`${emptyFile.name} is empty.`);
    } else if (oversizedFile) {
      setChatError(`${oversizedFile.name} exceeds the 10 MB per-file limit.`);
    } else if (chatAttachments.length + files.length > MAX_CHAT_ATTACHMENTS) {
      setChatError(`Attach up to ${MAX_CHAT_ATTACHMENTS} files per message.`);
    } else if ([...chatAttachments, ...files].reduce((total, file) => total + file.size, 0) > MAX_CHAT_TOTAL_ATTACHMENT_BYTES) {
      setChatError("The combined attachment size must be no larger than 20 MB.");
    } else {
      setChatAttachments((current) => [...current, ...files]);
      setChatError("");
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
    const timer = window.setTimeout(() => void loadRecentChats(chatSearch), showRecentChats ? 250 : 0);
    return () => window.clearTimeout(timer);
  }, [chatSearch, showRecentChats, loadRecentChats]);

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }, [chatMessages, chatBusy]);

  useEffect(() => {
    const textarea = chatInputRef.current;
    if (!textarea) return;
    textarea.style.height = "auto";
    textarea.style.height = `${textarea.scrollHeight}px`;
  }, [chatInput]);

  return <PortalLayout role="admin">
    <div className="-my-6 flex h-[calc(100dvh-144px)] min-h-[420px] flex-col gap-3 md:-my-8 md:gap-4 lg:h-[calc(100dvh-92px)]">
      <div className="flex shrink-0 justify-end">
        <Link to="/admin/programmes" className="inline-flex items-center gap-2 text-sm font-semibold text-navy hover:underline">Programme management <ArrowUpRight size={16} /></Link>
      </div>
      <section
        role="region"
        aria-labelledby="curriculum-assistant-heading"
        className="flex min-h-0 flex-1 flex-row overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm"
      >
        {chatFullscreen && <aside className="hidden h-full w-[284px] shrink-0 flex-col border-r border-indigo-100 bg-[#f7f8ff] p-5 md:flex">
          <div className="mb-6 flex items-center gap-3 px-1">
            <span className="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-indigo-100 text-navy"><GraduationCap size={24} /></span>
            <h2 className="text-sm font-bold leading-tight text-slate-900">Curriculum<br />AI Assistant</h2>
          </div>
          <div className="flex shrink-0 gap-2">
            <button type="button" onClick={startNewChat} disabled={chatBusy} className="inline-flex h-14 min-w-0 flex-[0_0_42%] items-center justify-center gap-1 whitespace-nowrap rounded-lg bg-navy px-1 text-xs font-semibold text-white shadow-sm transition hover:bg-[#102f5e] disabled:opacity-50">
              <Plus size={17} />New Chat
            </button>
            <button type="button" onClick={() => setShowCurriculumGenerator(true)} aria-label="Generate complete curriculum" title="Generate complete curriculum" className="inline-flex h-14 min-w-0 flex-1 items-center justify-center gap-1.5 rounded-lg bg-navy px-2 text-white shadow-sm transition hover:bg-[#102f5e]">
              <Sparkles size={16} />
              <span className="text-center text-[10px] font-semibold leading-tight">Generate complete curriculum</span>
            </button>
          </div>
          <label className="relative mt-4 block shrink-0">
            <Search size={16} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
            <input
              className="form-input h-10 border-indigo-100 bg-white pr-9 text-sm shadow-sm transition focus:border-indigo-300"
              style={{ paddingLeft: "2.5rem" }}
              aria-label="Search conversations"
              placeholder="Search conversations..."
              value={chatSearch}
              onChange={(event) => setChatSearch(event.target.value)}
            />
          </label>
          <h3 className="mb-2 mt-6 shrink-0 text-xs font-bold uppercase tracking-wide text-slate-600">Recent Chats</h3>
          <div className="min-h-0 flex-1 space-y-1 overflow-y-auto">
            {chatHistoryBusy && <p className="px-2 py-3 text-center text-xs text-slate-500">Loading chats…</p>}
            {!chatHistoryBusy && recentChats.length === 0 && <p className="px-2 py-3 text-xs leading-5 text-slate-500">{chatSearch ? "No matching conversations." : "Your conversations will appear here."}</p>}
            {recentChats.map((chat) => <div key={chat.id} className={`group rounded-xl px-2 py-2 ${activeChatId === chat.id ? "bg-indigo-100/80" : "hover:bg-indigo-50"}`}>
              {renamingChatId === chat.id ? <form className="flex flex-col gap-2" onSubmit={(event) => { event.preventDefault(); void renameRecentChat(chat.id); }}>
                <input className="form-input min-w-0 px-2 py-1 text-xs" aria-label="New conversation title" maxLength={120} value={chatRenameValue} onChange={(event) => setChatRenameValue(event.target.value)} />
                <div className="flex gap-2">
                  <button type="submit" className="text-xs font-semibold text-navy hover:underline">Save</button>
                  <button type="button" onClick={() => setRenamingChatId(null)} className="text-xs text-slate-500 hover:underline">Cancel</button>
                </div>
              </form> : <div className="flex items-start gap-2">
                <button type="button" onClick={() => void openRecentChat(chat.id)} className="flex min-w-0 flex-1 items-start gap-2 text-left">
                  <MessageCircle className="mt-0.5 shrink-0 text-slate-500" size={17} />
                  <span className="min-w-0">
                    <span className="block truncate text-xs font-medium text-slate-800">{chat.title}</span>
                    <span className="mt-0.5 block text-[11px] text-slate-500">{new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(new Date(chat.updated_at))}</span>
                  </span>
                </button>
                <div className="flex shrink-0 opacity-100 md:opacity-0 md:group-hover:opacity-100">
                  <button type="button" onClick={() => { setRenamingChatId(chat.id); setChatRenameValue(chat.title); }} aria-label={`Rename ${chat.title}`} title="Rename" className="rounded p-1 text-slate-500 hover:bg-white hover:text-navy"><Pencil size={13} /></button>
                  <button type="button" onClick={() => void deleteRecentChat(chat.id)} aria-label={`Delete ${chat.title}`} title="Delete" className="rounded p-1 text-slate-500 hover:bg-rose-50 hover:text-rose-700"><Trash2 size={13} /></button>
                </div>
              </div>}
            </div>)}
          </div>
        </aside>}
        <div className={chatFullscreen ? "flex min-w-0 flex-1 flex-col overflow-hidden bg-white" : "flex min-h-0 flex-1 flex-col overflow-hidden"}>
        <header className={`flex shrink-0 items-center justify-between gap-3 px-4 py-3.5 sm:px-5 ${chatFullscreen ? "border-b border-slate-100 bg-white text-slate-900" : "bg-navy text-white"}`}>
          <div className="flex min-w-0 items-center gap-3">
            <div className={`grid h-9 w-9 shrink-0 place-items-center rounded-xl ${chatFullscreen ? "bg-indigo-50 text-indigo-600" : "bg-white/15"}`}>{chatFullscreen ? <Sparkles size={19} /> : <MessageCircle size={19} />}</div>
            <div className="min-w-0">
              <h2 id="curriculum-assistant-heading" className="truncate text-sm font-bold sm:text-base">Curriculum AI Assistant</h2>
              {!chatFullscreen && <p className="mt-0.5 text-[11px] text-blue-100">Ask any question or get curriculum help</p>}
            </div>
          </div>
          <div className="flex shrink-0 items-center gap-1">
            <button type="button" onClick={() => setShowRecentChats(true)} aria-label="Recent chats" title="Recent chats" className={chatFullscreen ? "rounded-lg p-2 text-slate-500 hover:bg-slate-100 md:hidden" : "rounded-lg p-2 text-blue-100 hover:bg-white/15 hover:text-white"}><History size={17} /></button>
            {chatFullscreen && <button type="button" onClick={() => setShowCurriculumGenerator(true)} aria-label="Generate complete curriculum" title="Generate complete curriculum" className="rounded-lg p-2 text-slate-500 hover:bg-slate-100 md:hidden"><Sparkles size={18} /></button>}
            {!chatFullscreen && <button type="button" onClick={startNewChat} disabled={chatBusy} aria-label="New chat" title="New chat" className="rounded-lg p-2 text-blue-100 hover:bg-white/15 hover:text-white disabled:opacity-50"><Plus size={18} /></button>}
            {chatFullscreen && <button type="button" onClick={startNewChat} disabled={chatBusy} aria-label="New chat" title="New chat" className="rounded-lg p-2 text-slate-500 hover:bg-slate-100 disabled:opacity-50 md:hidden"><Plus size={18} /></button>}
          </div>
        </header>
        <div className={`flex min-h-0 flex-1 flex-col ${chatFullscreen ? "p-0" : "p-3 sm:p-4"}`}>
          {showRecentChats ? <div className="min-h-0 flex-1 overflow-y-auto rounded-xl bg-slate-50 p-3 sm:p-4">
            <div className="mb-3 flex items-center justify-between gap-2">
              <h3 className="text-sm font-bold text-ink">Recent chats</h3>
              <button type="button" onClick={() => setShowRecentChats(false)} className="text-xs font-semibold text-navy hover:underline">Back to chat</button>
            </div>
            <label className="relative mb-3 block">
              <Search size={15} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
              <input
                className="form-input h-10 border-slate-200 bg-white pr-9 text-sm shadow-sm transition focus:border-indigo-300"
                style={{ paddingLeft: "2.5rem" }}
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
          <div className={chatFullscreen ? "flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto bg-white px-4 py-6 sm:px-8" : "min-h-0 flex-1 space-y-3 overflow-y-auto rounded-xl bg-slate-50 p-3 sm:p-4"} aria-live="polite">
            {chatFullscreen && chatMessages.length === 0 && <div className="mx-auto my-auto flex w-full max-w-4xl flex-col items-center py-8 text-center sm:py-12">
              <div className="mb-3 grid h-20 w-28 place-items-center rounded-full bg-gradient-to-br from-indigo-50 to-blue-100 text-navy"><GraduationCap size={58} strokeWidth={1.7} /></div>
              <h1 className="text-2xl font-bold tracking-tight text-slate-950 sm:text-3xl">How can I help with your curriculum?</h1>
              <p className="mt-2 max-w-2xl text-sm leading-6 text-slate-600 sm:text-base">Ask questions, generate curricula, analyse regulations and explore your course library.</p>
              <div className="mt-6 grid w-full max-w-3xl grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
                {chatStarterPrompts.map(({ title, prompt, icon: Icon }) => <button
                  key={title}
                  type="button"
                  disabled={chatBusy}
                  onClick={() => void sendChatMessage(prompt)}
                  className="flex min-h-[58px] items-center gap-3 rounded-2xl border border-indigo-100 bg-white px-4 py-3 text-left text-xs font-medium text-slate-800 shadow-sm transition hover:border-indigo-300 hover:bg-indigo-50/50 disabled:opacity-50 sm:text-sm"
                >
                  <span className="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-indigo-50 text-indigo-700"><Icon size={16} /></span>
                  <span>{title}</span>
                </button>)}
              </div>
            </div>}
            {!chatFullscreen && chatMessages.length === 0 && <div className="flex gap-2.5">
              <span className="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-blue-100 text-navy"><Sparkles size={16} /></span>
              <p className="max-w-[85%] rounded-2xl rounded-tl-sm bg-white px-3.5 py-3 text-sm leading-6 text-slate-700 shadow-sm">
                Hello! I&apos;m your AI Assistant. Ask me anything, or get help with curriculum design!
              </p>
            </div>}
            {chatMessages.map((message, index) => <div key={`${index}-${message.role}`} className={`flex gap-2.5 ${chatFullscreen ? "mx-auto w-full max-w-5xl" : ""} ${message.role === "user" ? "justify-end" : ""}`}>
              {message.role === "assistant" && <span className={`grid h-8 w-8 shrink-0 place-items-center rounded-full ${chatFullscreen ? "bg-indigo-50 text-indigo-700" : "bg-blue-100 text-navy"}`}><Sparkles size={16} /></span>}
              <div className={`max-w-[90%] break-words rounded-2xl px-3.5 py-3 text-sm leading-6 ${chatFullscreen
                ? message.role === "user" ? "rounded-tr-sm bg-indigo-100 text-slate-900" : "rounded-tl-sm border border-slate-100 bg-white text-slate-700 shadow-sm"
                : message.role === "user" ? "rounded-tr-sm bg-navy text-white" : "rounded-tl-sm bg-white text-slate-700 shadow-sm"}`}>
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
                {message.role === "user" && !message.attachments?.length && <button type="button" disabled={chatBusy} onClick={() => editUserMessage(index)} className={`mt-1 inline-flex items-center gap-1 rounded-lg px-2 py-1 text-[11px] font-medium disabled:opacity-50 ${chatFullscreen ? "text-slate-500 hover:bg-white/70 hover:text-slate-800" : "text-white/70 hover:bg-white/10 hover:text-white"}`}>
                  <Pencil size={12} />Edit
                </button>}
              </div>
            </div>)}
            {chatBusy && <div className="flex items-center gap-2 text-sm text-slate-500"><LoaderCircle className="animate-spin" size={16} />Thinking…</div>}
            <div ref={chatEndRef} />
          </div>
          {!chatFullscreen && chatMessages.length === 0 && <div className="mt-3 flex flex-wrap gap-2">
            {suggestedQuestions.map((question) => <button key={question} type="button" disabled={chatBusy} onClick={() => void sendChatMessage(question)} className="rounded-full border border-slate-200 bg-white px-3 py-1.5 text-left text-xs font-medium text-slate-600 hover:border-blue-200 hover:bg-blue-50 hover:text-navy disabled:opacity-50">{question}</button>)}
          </div>}
          {chatError && <p role="alert" className={`mt-2 text-xs text-rose-700 ${chatFullscreen ? "px-4 sm:px-8" : ""}`}>{chatError}</p>}
          {editingMessageIndex !== null && <div className={`mt-3 flex items-center justify-between rounded-lg bg-blue-50 px-3 py-2 text-xs text-blue-900 ${chatFullscreen ? "mx-4 sm:mx-8" : ""}`}>
            <span>Editing a previous message. Newer messages will be replaced.</span>
            <button type="button" onClick={() => { setEditingMessageIndex(null); setChatInput(""); }} className="font-semibold hover:underline">Cancel</button>
          </div>}
          {chatAttachments.length > 0 && <div className={`mt-3 flex shrink-0 flex-wrap gap-2 ${chatFullscreen ? "mx-4 sm:mx-8" : ""}`} aria-label="Files to attach">
            {chatAttachments.map((file, index) => <span key={`${file.name}-${index}`} className="inline-flex max-w-full items-center gap-1.5 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs text-slate-700">
              {file.type.startsWith("image/") ? <Image size={14} /> : <FileText size={14} />}
              <span className="max-w-[220px] truncate">{file.name}</span>
              <button type="button" onClick={() => setChatAttachments((current) => current.filter((_, fileIndex) => fileIndex !== index))} aria-label={`Remove ${file.name}`} className="rounded p-0.5 text-slate-500 hover:bg-slate-200"><X size={13} /></button>
            </span>)}
          </div>}
          <form className={`mt-3 flex shrink-0 items-end gap-2 ${chatFullscreen ? "mx-auto w-full max-w-5xl px-4 sm:px-8" : ""}`} onSubmit={(event) => { event.preventDefault(); void sendChatMessage(chatInput, chatAttachments); }}>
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
                addChatAttachments(selectedFiles);
              }}
            />
            <button type="button" onClick={() => chatFileInputRef.current?.click()} disabled={chatBusy || chatAttachments.length >= MAX_CHAT_ATTACHMENTS} aria-label="Attach files or images" title="Attach files or images" className="inline-flex h-12 w-12 shrink-0 items-center justify-center rounded-xl border border-slate-200 text-slate-600 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50">
              <Plus size={20} />
            </button>
            <textarea
              ref={chatInputRef}
              className="form-input min-w-0 flex-1"
              aria-label="Message the curriculum assistant"
              placeholder="Ask a question or paste an image…"
              rows={1}
              value={chatInput}
              maxLength={2000}
              onChange={(event) => setChatInput(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
                  event.preventDefault();
                  event.currentTarget.form?.requestSubmit();
                }
              }}
              onPaste={(event) => {
                const imageItems = Array.from(event.clipboardData.items)
                  .filter((item) => item.kind === "file" && item.type.startsWith("image/"));
                if (imageItems.length === 0) return;
                event.preventDefault();
                const timestamp = Date.now();
                const files = imageItems.flatMap((item, index) => {
                  const blob = item.getAsFile();
                  if (!blob) return [];
                  const type = blob.type || item.type;
                  const extension = type === "image/jpeg" ? "jpg"
                    : type === "image/png" ? "png"
                      : type === "image/webp" ? "webp" : "img";
                  return [new File([blob], `pasted-image-${timestamp}-${index + 1}.${extension}`, {
                    type,
                    lastModified: timestamp,
                  })];
                });
                if (files.length === 0) {
                  setChatError("The pasted image could not be read.");
                  return;
                }
                addChatAttachments(files);
              }}
              disabled={chatBusy}
              style={{ maxHeight: "10rem", overflowY: "auto", resize: "none" }}
            />
            <button type="submit" disabled={(!chatInput.trim() && chatAttachments.length === 0) || chatBusy} className="inline-flex shrink-0 items-center justify-center gap-2 rounded-xl bg-navy px-3.5 py-2.5 text-sm font-semibold text-white hover:bg-[#102f5e] disabled:cursor-not-allowed disabled:opacity-50" aria-label="Send message">
              <Send size={16} /><span className="hidden sm:inline">Send</span>
            </button>
            {chatBusy && <button type="button" onClick={() => chatAbortController.current?.abort()} className="inline-flex shrink-0 items-center justify-center gap-2 rounded-xl border border-rose-200 bg-white px-3 py-2.5 text-sm font-semibold text-rose-700 hover:bg-rose-50" aria-label="Stop generating" title="Stop generating">
              <Square size={15} /><span className="hidden sm:inline">Stop</span>
            </button>}
          </form>
          <p className={`mt-2 shrink-0 pb-3 text-[11px] text-slate-400 ${chatFullscreen ? "px-4 text-center sm:px-8" : ""}`}>Enter to send · Shift+Enter for a new line · Paste an image with Ctrl+V or attach up to 4 PDFs, Word documents, or images (10 MB each).</p>
          </>}
        </div>
        </div>
      </section>
      <CurriculumGenerationDialog
        open={showCurriculumGenerator}
        programmes={programmes}
        initialProgrammeId={programmeId}
        onClose={() => setShowCurriculumGenerator(false)}
      />
    </div>
  </PortalLayout>;
}
