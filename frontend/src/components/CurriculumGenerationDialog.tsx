import { useEffect, useRef, useState, type FormEvent } from "react";
import axios from "axios";
import { CheckCircle2, Download, FileText, LoaderCircle, Sparkles, X } from "lucide-react";
import api from "../api/client";
import type { CurriculumGeneration, Programme } from "../types";

function getErrorMessage(error: unknown) {
  if (axios.isAxiosError(error)) {
    const detail: unknown = error.response?.data && typeof error.response.data === "object" && "detail" in error.response.data
      ? error.response.data.detail
      : undefined;
    if (typeof detail === "string") return detail;
    if (error.response) return `The server returned HTTP ${error.response.status}.`;
    if (error.code === "ERR_NETWORK") return "The backend could not be reached. Check that the API server is running.";
    if (error.code === "ECONNABORTED") return "The request timed out. Please try again.";
  }
  if (error instanceof Error) return error.message;
  return "The request could not be completed.";
}

type Props = {
  open: boolean;
  programmes: Programme[];
  initialProgrammeId: string;
  onClose: () => void;
};

export default function CurriculumGenerationDialog({
  open,
  programmes,
  initialProgrammeId,
  onClose,
}: Props) {
  const [programmeId, setProgrammeId] = useState(initialProgrammeId);
  const [sampleFile, setSampleFile] = useState<File | null>(null);
  const [generation, setGeneration] = useState<CurriculumGeneration | null>(null);
  const [starting, setStarting] = useState(false);
  const [downloadBusy, setDownloadBusy] = useState<"pdf" | "docx" | null>(null);
  const [saving, setSaving] = useState(false);
  const [savedToLibrary, setSavedToLibrary] = useState(false);
  const [error, setError] = useState("");
  const fileInput = useRef<HTMLInputElement>(null);
  const selectedProgramme = programmes.find((programme) => programme.id === programmeId);

  useEffect(() => {
    if (!programmeId && initialProgrammeId) setProgrammeId(initialProgrammeId);
  }, [initialProgrammeId, programmeId]);

  useEffect(() => {
    if (!generation || generation.status !== "generating") return;
    let active = true;
    let timer: number;
    const poll = async () => {
      try {
        const { data } = await api.get<CurriculumGeneration>(`/ai-generation/${generation.id}`);
        if (!active) return;
        setGeneration(data);
        if (data.status === "generating") timer = window.setTimeout(() => void poll(), 2500);
      } catch (reason) {
        if (active) setError(getErrorMessage(reason));
      }
    };
    timer = window.setTimeout(() => void poll(), 1200);
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [generation?.id, generation?.status]);

  async function startGeneration(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!programmeId || starting) return;
    setStarting(true);
    setError("");
    setGeneration(null);
    setSavedToLibrary(false);
    const payload = new FormData();
    if (sampleFile) payload.append("sample_curriculum", sampleFile);
    try {
      const { data } = await api.post<CurriculumGeneration>(`/ai-generation/programmes/${programmeId}`, payload);
      setGeneration(data);
    } catch (reason) {
      setError(getErrorMessage(reason));
    } finally {
      setStarting(false);
    }
  }

  async function download(format: "pdf" | "docx") {
    if (!generation || generation.status !== "completed") return;
    setDownloadBusy(format);
    setError("");
    try {
      const { data } = await api.get<Blob>(`/ai-generation/${generation.id}/export`, {
        params: { format },
        responseType: "blob",
      });
      const url = URL.createObjectURL(data);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `${selectedProgramme?.name ?? "curriculum"}-curriculum.${format}`;
      anchor.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (reason) {
      setError(getErrorMessage(reason));
    } finally {
      setDownloadBusy(null);
    }
  }

  async function saveToLibrary() {
    if (!generation || generation.status !== "completed" || saving || savedToLibrary) return;
    setSaving(true);
    setError("");
    try {
      await api.post("/curricula", {
        generation_job_id: generation.id,
        title: `${selectedProgramme?.name ?? "Programme"} Curriculum`,
      });
      setSavedToLibrary(true);
    } catch (reason) {
      setError(getErrorMessage(reason));
    } finally {
      setSaving(false);
    }
  }

  if (!open) return null;

  const progress = generation?.progress;
  return <div className="fixed inset-0 z-50 grid place-items-center bg-slate-950/50 p-4" role="presentation">
    <section
      aria-labelledby="curriculum-generation-title"
      aria-modal="true"
      className="max-h-[min(90vh,760px)] w-full max-w-2xl overflow-y-auto rounded-2xl bg-white shadow-2xl"
      role="dialog"
    >
      <header className="flex items-start justify-between gap-4 border-b border-slate-200 px-5 py-4 sm:px-7">
        <div>
          <div className="flex items-center gap-2 text-sm font-semibold text-indigo-700"><Sparkles size={16} />Complete curriculum generator</div>
          <h2 id="curriculum-generation-title" className="mt-1 text-xl font-bold text-slate-950">Generate every semester automatically</h2>
          <p className="mt-1 text-sm leading-5 text-slate-600">The backend analyses the reference, generates and saves each semester, validates the complete draft, and prepares full PDF and Word exports.</p>
        </div>
        <button type="button" onClick={onClose} aria-label="Close curriculum generator" className="rounded-lg p-2 text-slate-500 hover:bg-slate-100"><X size={18} /></button>
      </header>

      <div className="space-y-5 px-5 py-5 sm:px-7">
        {!generation && <form className="space-y-4" onSubmit={(event) => void startGeneration(event)}>
          <label className="block text-sm font-semibold text-slate-700">
            Programme
            <select
              className="form-input mt-1.5 w-full"
              value={programmeId}
              onChange={(event) => setProgrammeId(event.target.value)}
              required
            >
              <option value="">Select a programme</option>
              {programmes.map((programme) => <option key={programme.id} value={programme.id}>
                {programme.name} · {programme.university_name} · {programme.semester_count} semesters
              </option>)}
            </select>
          </label>
          <div>
            <label htmlFor="sample-curriculum-pdf" className="block text-sm font-semibold text-slate-700">Sample curriculum PDF (optional)</label>
            <input
              ref={fileInput}
              id="sample-curriculum-pdf"
              type="file"
              accept=".pdf,application/pdf"
              className="sr-only"
              onChange={(event) => setSampleFile(event.currentTarget.files?.[0] ?? null)}
            />
            <div className="mt-1.5 flex items-center gap-2">
              <button type="button" onClick={() => fileInput.current?.click()} className="flex min-w-0 flex-1 items-center gap-3 rounded-xl border border-dashed border-slate-300 px-4 py-3 text-left hover:border-indigo-300 hover:bg-indigo-50/40">
                <FileText size={18} className="shrink-0 text-slate-500" />
                <span className="min-w-0 truncate text-sm text-slate-700">{sampleFile?.name ?? "Choose a text-based PDF to use as the structure reference"}</span>
              </button>
              {sampleFile && <button type="button" onClick={() => { setSampleFile(null); if (fileInput.current) fileInput.current.value = ""; }} className="rounded p-2 text-slate-500 hover:bg-slate-100" aria-label="Remove sample PDF"><X size={15} /></button>}
            </div>
          </div>
          <p className="rounded-lg bg-amber-50 px-3 py-2 text-xs leading-5 text-amber-900">Course codes, credits, categories, and L-T-P hours come from the existing Course Library. Missing textbook/reference data will be identified for review, not fabricated.</p>
          <button type="submit" disabled={!programmeId || programmes.length === 0 || starting} className="inline-flex w-full items-center justify-center gap-2 rounded-xl bg-navy px-4 py-3 text-sm font-semibold text-white hover:bg-[#102f5e] disabled:cursor-not-allowed disabled:opacity-50">
            {starting ? <LoaderCircle size={16} className="animate-spin" /> : <Sparkles size={16} />}
            {starting ? "Starting generation…" : "Generate complete curriculum"}
          </button>
          {programmes.length === 0 && <p className="text-sm text-rose-700">Create an active programme and add Course Library courses before generating.</p>}
        </form>}

        {generation && <div className="space-y-4">
          <div className="flex items-start gap-3 rounded-xl border border-indigo-100 bg-indigo-50/60 p-4">
            {generation.status === "completed" ? <CheckCircle2 size={20} className="mt-0.5 shrink-0 text-emerald-600" /> : <LoaderCircle size={20} className="mt-0.5 shrink-0 animate-spin text-indigo-700" />}
            <div className="min-w-0">
              <p className="font-semibold text-slate-900">{generation.status === "completed" ? "Curriculum generation complete" : generation.status === "failed" ? "Curriculum generation failed" : "Generating the complete curriculum"}</p>
              <p className="mt-1 text-sm leading-5 text-slate-600">{progress?.message ?? generation.failure_reason ?? "Preparing curriculum status…"}</p>
              {progress && <p className="mt-2 text-xs font-medium text-slate-500">
                {progress.completed_semesters} of {progress.total_semesters} semesters saved
                {progress.current_semester ? ` · working on Semester ${progress.current_semester}` : ""}
              </p>}
            </div>
          </div>

          {generation.status === "completed" && <div className="flex flex-wrap gap-2">
            <button type="button" onClick={() => void download("pdf")} disabled={downloadBusy !== null} className="inline-flex items-center gap-2 rounded-lg bg-navy px-4 py-2.5 text-sm font-semibold text-white disabled:opacity-50">
              {downloadBusy === "pdf" ? <LoaderCircle size={15} className="animate-spin" /> : <Download size={15} />}Download complete PDF
            </button>
            <button type="button" onClick={() => void download("docx")} disabled={downloadBusy !== null} className="inline-flex items-center gap-2 rounded-lg border border-slate-300 px-4 py-2.5 text-sm font-semibold text-slate-700 disabled:opacity-50">
              {downloadBusy === "docx" ? <LoaderCircle size={15} className="animate-spin" /> : <Download size={15} />}Download complete Word
            </button>
            <button type="button" onClick={() => void saveToLibrary()} disabled={saving || savedToLibrary} className="inline-flex items-center gap-2 rounded-lg border border-slate-300 px-4 py-2.5 text-sm font-semibold text-slate-700 disabled:opacity-50">
              {savedToLibrary ? <CheckCircle2 size={15} /> : saving ? <LoaderCircle size={15} className="animate-spin" /> : <FileText size={15} />}
              {savedToLibrary ? "Saved to Curriculum Library" : "Save draft to library"}
            </button>
            <button type="button" onClick={() => { setGeneration(null); setSampleFile(null); setSavedToLibrary(false); setError(""); }} className="rounded-lg px-3 py-2.5 text-sm font-semibold text-slate-600 hover:bg-slate-100">Start another</button>
          </div>}

          {generation.status === "failed" && <button type="button" onClick={() => { setGeneration(null); setError(""); }} className="rounded-lg border border-slate-300 px-3 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-50">Try again</button>}
        </div>}
        {error && <p role="alert" className="rounded-lg bg-rose-50 px-3 py-2 text-sm text-rose-800">{error}</p>}
      </div>
    </section>
  </div>;
}
