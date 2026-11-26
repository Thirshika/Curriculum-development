import { useCallback, useEffect, useRef, useState } from "react";
import axios from "axios";
import { ArrowUpRight, Library, LoaderCircle, MessageCircle, Minus, Save, Send, Sparkles, Upload, X } from "lucide-react";
import { Link } from "react-router-dom";
import api from "../api/client";
import PortalLayout from "../components/PortalLayout";
import type { CurriculumGeneration, Programme } from "../types";

function getErrorMessage(error: unknown) {
  if (axios.isAxiosError(error)) return error.response?.data?.detail ?? "The request could not be completed.";
  if (error instanceof SyntaxError) return "The curriculum editor contains invalid JSON.";
  return "The request could not be completed.";
}

function toEditorValue(job: CurriculumGeneration) {
  return job.curriculum ? JSON.stringify(job.curriculum, null, 2) : "";
}

type ChatMessage = {
  role: "user" | "assistant";
  content: string;
};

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
  const chatEndRef = useRef<HTMLDivElement>(null);
  const selectedProgramme = programmes.find((programme) => programme.id === programmeId);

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

  async function sendChatMessage(message: string) {
    const content = message.trim();
    if (!content || chatBusy) return;

    const nextMessages = [...chatMessages, { role: "user" as const, content }].slice(-12);
    setChatMessages(nextMessages);
    setChatInput("");
    setChatError("");
    setChatBusy(true);
    try {
      const { data } = await api.post<{ reply: string }>("/ai-generation/chat", {
        messages: nextMessages,
        ...(selectedProgramme ? { programme_id: selectedProgramme.id } : {}),
      });
      const assistantMessage: ChatMessage = { role: "assistant", content: data.reply };
      setChatMessages((current) => [...current, assistantMessage].slice(-12));
    } catch (reason) {
      setChatError(getErrorMessage(reason));
    } finally {
      setChatBusy(false);
    }
  }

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

    <div className="fixed bottom-4 right-4 z-40 sm:bottom-6 sm:right-6">
      {chatOpen ? <section
        role="dialog"
        aria-labelledby="curriculum-assistant-heading"
        className="flex h-[min(680px,calc(100dvh-2rem))] w-[calc(100vw-2rem)] max-w-[440px] flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl"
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
            <button type="button" onClick={() => setChatOpen(false)} aria-label="Minimize chatbot" title="Minimize" className="rounded-lg p-2 text-blue-100 hover:bg-white/15 hover:text-white"><Minus size={18} /></button>
            <button type="button" onClick={() => setChatOpen(false)} aria-label="Close chatbot" title="Close" className="rounded-lg p-2 text-blue-100 hover:bg-white/15 hover:text-white"><X size={18} /></button>
          </div>
        </header>
        <div className="flex min-h-0 flex-1 flex-col p-3 sm:p-4">
          <div className="min-h-0 flex-1 space-y-3 overflow-y-auto rounded-xl bg-slate-50 p-3 sm:p-4" aria-live="polite">
            {chatMessages.length === 0 && <div className="flex gap-2.5">
              <span className="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-blue-100 text-navy"><Sparkles size={16} /></span>
              <p className="max-w-[85%] rounded-2xl rounded-tl-sm bg-white px-3.5 py-3 text-sm leading-6 text-slate-700 shadow-sm">
                Hello! I&apos;m your AI Assistant. Ask me anything, or get help with curriculum design!
              </p>
            </div>}
            {chatMessages.map((message, index) => <div key={`${index}-${message.role}`} className={`flex gap-2.5 ${message.role === "user" ? "justify-end" : ""}`}>
              {message.role === "assistant" && <span className="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-blue-100 text-navy"><Sparkles size={16} /></span>}
              <p className={`max-w-[85%] whitespace-pre-wrap break-words rounded-2xl px-3.5 py-3 text-sm leading-6 ${message.role === "user" ? "rounded-tr-sm bg-navy text-white" : "rounded-tl-sm bg-white text-slate-700 shadow-sm"}`}>{message.content}</p>
            </div>)}
            {chatBusy && <div className="flex items-center gap-2 text-sm text-slate-500"><LoaderCircle className="animate-spin" size={16} />Thinking…</div>}
            <div ref={chatEndRef} />
          </div>
          {chatMessages.length === 0 && <div className="mt-3 flex flex-wrap gap-2">
            {suggestedQuestions.map((question) => <button key={question} type="button" disabled={chatBusy} onClick={() => void sendChatMessage(question)} className="rounded-full border border-slate-200 bg-white px-3 py-1.5 text-left text-xs font-medium text-slate-600 hover:border-blue-200 hover:bg-blue-50 hover:text-navy disabled:opacity-50">{question}</button>)}
          </div>}
          {chatError && <p role="alert" className="mt-2 text-xs text-rose-700">{chatError}</p>}
          <form className="mt-3 flex shrink-0 gap-2" onSubmit={(event) => { event.preventDefault(); void sendChatMessage(chatInput); }}>
            <input
              className="form-input min-w-0 flex-1"
              aria-label="Message the curriculum assistant"
              placeholder="Ask a question…"
              value={chatInput}
              maxLength={2000}
              onChange={(event) => setChatInput(event.target.value)}
              disabled={chatBusy}
            />
            <button type="submit" disabled={!chatInput.trim() || chatBusy} className="inline-flex shrink-0 items-center justify-center gap-2 rounded-xl bg-navy px-3.5 py-2.5 text-sm font-semibold text-white hover:bg-[#102f5e] disabled:cursor-not-allowed disabled:opacity-50" aria-label="Send message">
              <Send size={16} /><span className="hidden sm:inline">Send</span>
            </button>
          </form>
          <p className="mt-2 shrink-0 text-[11px] text-slate-400">AI responses can be inaccurate. Verify curriculum and regulatory details before relying on them.</p>
        </div>
      </section> : <button
        type="button"
        onClick={() => setChatOpen(true)}
        aria-label="Open Curriculum AI Assistant"
        title="Curriculum AI Assistant"
        className="grid h-14 w-14 place-items-center rounded-full bg-navy text-white shadow-lg transition hover:-translate-y-0.5 hover:bg-[#102f5e] hover:shadow-xl focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-navy sm:h-16 sm:w-16"
      >
        <MessageCircle size={27} />
      </button>}
    </div>
  </PortalLayout>;
}
