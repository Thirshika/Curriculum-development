import { useEffect, useRef, useState, type FormEvent } from "react";
import axios from "axios";
import { CheckCircle2, CircleAlert, Download, FileText, LoaderCircle, Send, Sparkles, X } from "lucide-react";
import api from "../api/client";
import type { CurriculumCourse, CurriculumDocumentBlock, CurriculumGeneration, Programme } from "../types";

const classicTemplatePreview = new URL("../assets/templates/classic-academic.svg", import.meta.url).href;
const modernTemplatePreview = new URL("../assets/templates/modern-teal.svg", import.meta.url).href;
const minimalTemplatePreview = new URL("../assets/templates/minimal-monochrome.svg", import.meta.url).href;

function normalizedSectionTitle(value: string) {
  return value.toLocaleLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
}

function curriculumSectionKey(value: string) {
  const heading = normalizedSectionTitle(value);
  if (["contents", "table of contents", "cover", "cover page", "title page"].includes(heading)) return "front_matter";
  if (heading.includes("detailed syllabus") || heading.includes("course syllabus") || heading === "syllabus" || heading === "syllabi") return "detailed_syllabi";
  if (heading.includes("co pso") || heading.includes("course outcome programme specific")) return "co_pso_mapping";
  if (heading.includes("co po") || heading.includes("course outcome programme outcome")) return "co_po_mapping";
  if (heading.includes("specific outcome") || /\bpso\b/.test(heading)) return "programme_specific_outcomes";
  if (heading.includes("educational objective") || /\bpeo\b/.test(heading)) return "programme_educational_objectives";
  if (heading.includes("programme outcome") || /\bpo\b/.test(heading)) return "programme_outcomes";
  if (heading.includes("credit distribution") || heading.includes("credit summary")) return "credit_distribution";
  if (
    heading.includes("curriculum structure")
    || heading.includes("course structure")
    || ["semester wise", "semester structure", "semester curriculum", "semester plan", "semester schedule"].some((phrase) => heading.includes(phrase))
  ) return "semesters";
  if (heading.includes("overview") || heading.includes("introduction") || heading.includes("programme description")) return "programme_overview";
  return `custom:${normalizedSectionTitle(value)}`;
}

function syllabusSectionKey(value: string) {
  const heading = normalizedSectionTitle(value);
  if (heading.includes("objective")) return "learning_objectives";
  if (heading.includes("outcome") || /\bco\b/.test(heading)) return "course_outcomes";
  if (heading.includes("unit") || heading.includes("syllabus") || heading.includes("course content")) return "units";
  if (heading.includes("teach") || heading.includes("pedagog") || heading.includes("methodology")) return "teaching_methods";
  if (heading.includes("assess") || heading.includes("evaluation")) return "assessment_methods";
  if (heading.includes("resource") || heading.includes("reference") || heading.includes("textbook")) return "learning_resources";
  if (heading.includes("description") || heading.includes("course overview")) return "description";
  return `custom:${normalizedSectionTitle(value)}`;
}

function semesterColumnValue(course: CurriculumCourse, column: string) {
  const heading = normalizedSectionTitle(column);
  if (heading.includes("code") || heading.includes("number") || heading.includes("no")) return course.course_code;
  if (heading.includes("title") || heading.includes("name") || heading.includes("subject") || heading.includes("paper")) return course.title;
  if (heading.includes("category") || heading.includes("type")) return course.category;
  if (heading.includes("credit")) return course.credits;
  if (heading.includes("lecture") && !heading.includes("tutorial")) return course.lecture_hours ?? "—";
  if (heading.includes("tutorial")) return course.tutorial_hours ?? "—";
  if (heading.includes("practical") || heading.includes("lab")) return course.practical_hours ?? "—";
  if (heading.includes("hour") || heading.includes("ltp")) {
    return [course.lecture_hours, course.tutorial_hours, course.practical_hours].map((hours) => hours ?? "—").join("-");
  }
  return "";
}

function DocumentBlockPreview({ block, depth = 0 }: { block: CurriculumDocumentBlock; depth?: number }) {
  return <section className={depth ? "mt-4 border-l-2 border-slate-200 pl-4" : ""}>
    {depth > 0 && <h4 className="text-sm font-semibold text-slate-800">{block.title}</h4>}
    {block.content && <p className="mt-2 whitespace-pre-wrap text-sm leading-6 text-slate-700">{block.content}</p>}
    {block.items.length > 0 && <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-slate-700">
      {block.items.map((item, index) => <li key={`${index}-${item}`}>{item}</li>)}
    </ul>}
    {block.table_headers.length > 0 && <div className="mt-3 overflow-x-auto">
      <table className="min-w-full border-collapse text-left text-sm">
        <thead><tr>{block.table_headers.map((header) => <th key={header} className="border border-slate-300 bg-slate-100 px-3 py-2 font-semibold">{header}</th>)}</tr></thead>
        <tbody>{block.table_rows.map((row, rowIndex) => <tr key={rowIndex}>
          {block.table_headers.map((_header, columnIndex) => <td key={columnIndex} className="border border-slate-300 px-3 py-2">{row[columnIndex] ?? ""}</td>)}
        </tr>)}</tbody>
      </table>
    </div>}
    {block.subsections?.map((subsection, index) => <DocumentBlockPreview key={`${subsection.title}-${index}`} block={subsection} depth={depth + 1} />)}
  </section>;
}

function CourseSyllabusSection({ course, label }: { course: CurriculumCourse; label: string }) {
  const key = syllabusSectionKey(label);
  if (key.startsWith("custom:")) {
    const section = (course.syllabus_sections ?? []).find(
      (item) => normalizedSectionTitle(item.title) === key.slice("custom:".length),
    );
    return section ? <DocumentBlockPreview block={section} /> : null;
  }
  const values = key === "learning_objectives" ? course.learning_objectives
    : key === "course_outcomes" ? course.course_outcomes.map((item) => `${item.code}: ${item.statement}`)
      : key === "units" ? course.units.map((unit) => `Unit ${unit.unit_number}: ${unit.title}. ${unit.topics.join(", ")}`)
        : key === "teaching_methods" ? course.teaching_methods
          : key === "assessment_methods" ? course.assessment_methods
            : key === "learning_resources" ? course.learning_resources
              : [];
  if (key === "description") {
    return course.description ? <div className="mt-3">
      <h4 className="text-xs font-semibold uppercase tracking-wide text-slate-500">{label}</h4>
      <p className="mt-2 whitespace-pre-wrap text-sm leading-6 text-slate-700">{course.description}</p>
    </div> : null;
  }
  if (!values.length) return null;
  return <div className="mt-3">
    <h4 className="text-xs font-semibold uppercase tracking-wide text-slate-500">{label}</h4>
    <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-slate-700">
      {values.map((value, index) => <li key={`${index}-${value}`}>{value}</li>)}
    </ul>
  </div>;
}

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

type SourcePreference = "library_only" | "library_with_ai" | "ai_only";
type TemplateId = "classic" | "modern" | "minimal";
type GenerationStreamEvent =
  | { type: "snapshot"; generation: CurriculumGeneration }
  | { type: "error"; detail: string };

function consumeGenerationStream(
  responseText: string,
  cursor: { position: number },
  buffer: { value: string },
  onEvent: (event: GenerationStreamEvent) => void,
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
    if (data) onEvent(JSON.parse(data) as GenerationStreamEvent);
    boundary = buffer.value.indexOf("\n\n");
  }
  if (flush && buffer.value.trim()) {
    const data = buffer.value.split("\n").filter((line) => line.startsWith("data:")).map((line) => line.slice(5).trim()).join("\n");
    if (data) onEvent(JSON.parse(data) as GenerationStreamEvent);
    buffer.value = "";
  }
}

function getLastStreamedPropertyValue(streamedText: string, propertyPattern: RegExp) {
  let latestValueStart = -1;
  let latestMatch = propertyPattern.exec(streamedText);
  while (latestMatch !== null) {
    latestValueStart = propertyPattern.lastIndex;
    latestMatch = propertyPattern.exec(streamedText);
  }
  if (latestValueStart < 0) return "";

  const rawValue = streamedText.slice(latestValueStart);
  let escaped = false;
  let valueEnd = rawValue.length;
  for (let index = 0; index < rawValue.length; index += 1) {
    if (escaped) {
      escaped = false;
    } else if (rawValue[index] === "\\") {
      escaped = true;
    } else if (rawValue[index] === "\"") {
      valueEnd = index;
      break;
    }
  }
  const encodedValue = rawValue.slice(0, valueEnd);
  try {
    return JSON.parse(`"${encodedValue}"`) as string;
  } catch {
    return encodedValue.replace(/\\n/g, "\n").replace(/\\t/g, "\t");
  }
}

function getStreamedCurriculumText(streamedText: string) {
  return getLastStreamedPropertyValue(
    streamedText,
    /"(?:programme_overview|title|description|statement)"\s*:\s*"/g,
  );
}

const templateOptions: { id: TemplateId; name: string; description: string; image: string }[] = [
  {
    id: "classic",
    name: "Classic Academic",
    description: "Serif · navy, teal & gold · Letter",
    image: classicTemplatePreview,
  },
  {
    id: "modern",
    name: "Modern Teal",
    description: "Sans-serif · teal accents · A4",
    image: modernTemplatePreview,
  },
  {
    id: "minimal",
    name: "Minimal Monochrome",
    description: "Sans-serif · grayscale · A4",
    image: minimalTemplatePreview,
  },
];

export default function CurriculumGenerationDialog({
  open,
  programmes,
  initialProgrammeId,
  onClose,
}: Props) {
  const [programmeId, setProgrammeId] = useState(initialProgrammeId);
  const [sourcePreference, setSourcePreference] = useState<SourcePreference>("library_with_ai");
  const [templateId, setTemplateId] = useState<TemplateId>("classic");
  const [generationPreferences, setGenerationPreferences] = useState("");
  const [sampleFile, setSampleFile] = useState<File | null>(null);
  const [generation, setGeneration] = useState<CurriculumGeneration | null>(null);
  const [starting, setStarting] = useState(false);
  const [downloadBusy, setDownloadBusy] = useState<"pdf" | "docx" | null>(null);
  const [saving, setSaving] = useState(false);
  const [savedToLibrary, setSavedToLibrary] = useState(false);
  const [changeRequest, setChangeRequest] = useState("");
  const [sendingChange, setSendingChange] = useState(false);
  const [error, setError] = useState("");
  const fileInput = useRef<HTMLInputElement>(null);
  const selectedProgramme = programmes.find((programme) => programme.id === programmeId);

  useEffect(() => {
    if (!programmeId && initialProgrammeId) setProgrammeId(initialProgrammeId);
  }, [initialProgrammeId, programmeId]);

  useEffect(() => {
    if (!generation || generation.status !== "generating") return;
    let active = true;
    let fallbackTimer: number | undefined;
    let fallbackStarted = false;
    let streamCompleted = false;
    let streamError = "";
    const controller = new AbortController();
    const cursor = { position: 0 };
    const buffer = { value: "" };

    const poll = async () => {
      try {
        const { data } = await api.get<CurriculumGeneration>(`/ai-generation/${generation.id}`);
        if (!active) return;
        setGeneration(data);
        setError("");
        if (data.status === "generating") {
          fallbackTimer = window.setTimeout(() => void poll(), 1500);
        }
      } catch (reason) {
        if (!active) return;
        setError(getErrorMessage(reason));
        fallbackTimer = window.setTimeout(() => void poll(), 3000);
      }
    };
    const startFallback = (message: string) => {
      if (!active || fallbackStarted) return;
      fallbackStarted = true;
      setError(message);
      void poll();
    };
    const handleEvent = (event: GenerationStreamEvent) => {
      if (event.type === "error") {
        startFallback(event.detail || "Live generation updates stopped. Checking generation status instead.");
        return;
      }
      setGeneration(event.generation);
      if (event.generation.status !== "generating") streamCompleted = true;
    };

    void api.get<string>(`/ai-generation/${generation.id}/stream`, {
      signal: controller.signal,
      responseType: "text",
      onDownloadProgress: (progressEvent) => {
        const request = progressEvent.event?.target;
        if (!(request instanceof XMLHttpRequest)) return;
        try {
          consumeGenerationStream(request.responseText, cursor, buffer, handleEvent);
        } catch {
          streamError = "The live curriculum update stream returned invalid data.";
        }
      },
    }).then(({ data }) => {
      if (!active) return;
      if (typeof data === "string") {
        try {
          consumeGenerationStream(data, cursor, buffer, handleEvent, true);
        } catch {
          streamError = "The live curriculum update stream returned invalid data.";
        }
      }
      if (streamError) {
        startFallback(streamError);
      } else if (!streamCompleted) {
        startFallback("Live generation updates ended unexpectedly. Checking generation status instead.");
      }
    }).catch((reason: unknown) => {
      if (!active || axios.isCancel(reason) || (axios.isAxiosError(reason) && reason.code === "ERR_CANCELED")) return;
      startFallback(`Live updates disconnected. Checking generation status instead. ${getErrorMessage(reason)}`);
    });

    return () => {
      active = false;
      controller.abort();
      if (fallbackTimer !== undefined) window.clearTimeout(fallbackTimer);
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
    payload.append("source_preference", sourcePreference);
    payload.append("template_id", templateId);
    if (generationPreferences.trim()) {
      payload.append("generation_preferences", generationPreferences.trim());
    }
    if (sampleFile) payload.append("sample_curriculum", sampleFile);
    try {
      const { data } = await api.post<CurriculumGeneration>(
        `/ai-generation/programmes/${programmeId}`,
        payload,
        { headers: { "Content-Type": "multipart/form-data" } },
      );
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

  async function sendChange(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!generation || !changeRequest.trim() || sendingChange) return;
    setSendingChange(true);
    setError("");
    try {
      const { data } = await api.post<CurriculumGeneration>(
        `/ai-generation/${generation.id}/changes`,
        { instruction: changeRequest.trim() },
      );
      setGeneration(data);
      setChangeRequest("");
    } catch (reason) {
      setError(getErrorMessage(reason));
    } finally {
      setSendingChange(false);
    }
  }

  if (!open) return null;

  const progress = generation?.progress;
  const selectedTemplate = templateOptions.find((option) => option.id === templateId) ?? templateOptions[0];
  const preview = generation?.curriculum ?? generation?.partial_curriculum ?? null;
  const previewSemesters = preview?.semesters ?? [];
  const streamedOverview = progress?.stage === "planning_programme" && progress.streamed_text
    ? getLastStreamedPropertyValue(progress.streamed_text, /"programme_overview"\s*:\s*"/g)
    : "";
  const programmeOverview = preview?.programme_overview || streamedOverview;
  const aiGeneratedCourseCount = previewSemesters.reduce(
    (count, semester) => count + semester.courses.filter((course) => course.origin === "ai_generated").length,
    0,
  );
  const previewCourseCount = previewSemesters.reduce((count, semester) => count + semester.courses.length, 0);
  const generationInProgress = starting || generation?.status === "generating";
  const progressPercent = generation?.status === "completed"
    ? 100
    : progress && progress.total_semesters > 0
      ? Math.round((progress.completed_semesters / progress.total_semesters) * 100)
      : 0;
  const documentSectionOrder = generation?.sample_structure?.section_order.length
    ? [...generation.sample_structure.section_order]
    : [
      "Programme Overview",
      "Programme Educational Objectives",
      "Programme Outcomes",
      "Programme-Specific Outcomes",
      "Course Structure",
      "Detailed Syllabi",
      "Credit Distribution",
      "CO-PO Mapping",
      "CO-PSO Mapping",
    ];
  if (
    generation?.sample_structure?.syllabus_sections.length
    && !documentSectionOrder.some((label) => curriculumSectionKey(label) === "detailed_syllabi")
  ) {
    const semesterSection = documentSectionOrder.findIndex((label) => curriculumSectionKey(label) === "semesters");
    documentSectionOrder.splice(semesterSection >= 0 ? semesterSection + 1 : documentSectionOrder.length, 0, "Detailed Syllabi");
  }
  const syllabusSectionOrder = generation?.sample_structure?.syllabus_sections.length
    ? generation.sample_structure.syllabus_sections
    : [
      "Learning Objectives",
      "Course Outcomes",
      "Detailed Syllabus Units",
      "Teaching Methods",
      "Assessment Methods",
      "Learning Resources",
      "Course Description",
    ];

  function renderDocumentSection(label: string, index: number) {
    const key = curriculumSectionKey(label);
    const sectionClass = "mt-8";
    if (key === "front_matter") return null;
    if (key === "programme_overview") {
      return <section key={`${key}-${index}`} className={sectionClass}>
        <h2 className="text-lg font-bold text-slate-900">{label}</h2>
        {programmeOverview
          ? <p className="mt-2 whitespace-pre-wrap text-sm leading-7 text-slate-700">{programmeOverview}</p>
          : generationInProgress
            ? <p className="mt-2 text-sm text-slate-500">The programme overview is being generated.</p>
            : null}
      </section>;
    }
    if (key === "programme_educational_objectives" && preview?.programme_educational_objectives?.length) {
      return <section key={`${key}-${index}`} className={sectionClass}>
        <h2 className="text-lg font-bold text-slate-900">{label}</h2>
        <ol className="mt-3 list-decimal space-y-2 pl-5 text-sm leading-6 text-slate-700">
          {preview.programme_educational_objectives.map((objective, objectiveIndex) => <li key={`${objectiveIndex}-${objective}`}>{objective}</li>)}
        </ol>
      </section>;
    }
    if ((key === "programme_outcomes" || key === "programme_specific_outcomes")
      && (key === "programme_outcomes" ? preview?.programme_outcomes : preview?.programme_specific_outcomes)?.length) {
      const outcomes = key === "programme_outcomes" ? preview?.programme_outcomes ?? [] : preview?.programme_specific_outcomes ?? [];
      return <section key={`${key}-${index}`} className={sectionClass}>
        <h2 className="text-lg font-bold text-slate-900">{label}</h2>
        <div className="mt-3 space-y-3">
          {outcomes.map((outcome) => <p key={outcome.code} className="text-sm leading-6 text-slate-700"><strong>{outcome.code}:</strong> {outcome.statement}</p>)}
        </div>
      </section>;
    }
    if (key === "semesters" && previewSemesters.length) {
      return <section key={`${key}-${index}`} className="mt-10 border-t border-slate-200 pt-7">
        <h2 className="text-xl font-bold text-slate-900">{label}</h2>
        <div className="mt-4 space-y-5">
          {previewSemesters.map((semester) => <section key={semester.semester_number} className="rounded-lg border border-slate-200 p-4">
            <h3 className="font-semibold text-slate-900">Semester {semester.semester_number}: {semester.title}</h3>
            <div className="mt-3 overflow-x-auto">
              <table className="min-w-full border-collapse text-left text-sm">
                <thead><tr>{(generation?.sample_structure?.semester_table_columns.length
                  ? generation.sample_structure.semester_table_columns
                  : ["Course code", "Course title", "Category", "Credits", "L-T-P hours"]).map((column) =>
                    <th key={column} className="border border-slate-300 bg-slate-100 px-3 py-2">{column}</th>)}</tr></thead>
                <tbody>{semester.courses.map((course) => <tr key={course.course_code}>
                  {(generation?.sample_structure?.semester_table_columns.length
                    ? generation.sample_structure.semester_table_columns
                    : ["Course code", "Course title", "Category", "Credits", "L-T-P hours"]).map((column) =>
                      <td key={column} className="border border-slate-300 px-3 py-2">{semesterColumnValue(course, column)}</td>)}
                </tr>)}</tbody>
              </table>
            </div>
          </section>)}
        </div>
      </section>;
    }
    if (key === "detailed_syllabi" && previewSemesters.length) {
      return <section key={`${key}-${index}`} className="mt-10 border-t border-slate-200 pt-7">
        <h2 className="text-xl font-bold text-slate-900">{label}</h2>
        <div className="mt-4 space-y-5">
          {previewSemesters.flatMap((semester) => semester.courses.map((course) =>
            <section key={course.course_code} className="rounded-lg border border-slate-200 p-4">
              <h3 className="font-semibold text-slate-900">{course.course_code} · {course.title}</h3>
              <p className="mt-1 text-xs text-slate-500">{course.category}{course.origin === "ai_generated" ? " · AI proposed" : ""} · {course.credits} credits</p>
              {syllabusSectionOrder.map((syllabusLabel, syllabusIndex) =>
                <CourseSyllabusSection key={`${syllabusIndex}-${syllabusLabel}`} course={course} label={syllabusLabel} />)}
            </section>))}
        </div>
      </section>;
    }
    if (key === "credit_distribution" && preview?.credit_distribution?.length) {
      return <section key={`${key}-${index}`} className={sectionClass}>
        <h2 className="text-lg font-bold text-slate-900">{label}</h2>
        <ul className="mt-3 list-disc space-y-1 pl-5 text-sm text-slate-700">
          {preview.credit_distribution.map((row) => <li key={row.semester_number}>Semester {row.semester_number}: {row.credits} credits</li>)}
        </ul>
      </section>;
    }
    if ((key === "co_po_mapping" || key === "co_pso_mapping") && preview?.[key]?.length) {
      return <section key={`${key}-${index}`} className={sectionClass}>
        <h2 className="text-lg font-bold text-slate-900">{label}</h2>
        <div className="mt-3 space-y-2 text-sm text-slate-700">
          {preview[key]?.map((mapping, mappingIndex) => <p key={`${mapping.course_code}-${mapping.course_outcome_code}-${mappingIndex}`}>
            <strong>{mapping.course_code} {mapping.course_outcome_code}:</strong> {mapping.programme_outcome_codes.join(", ")}
          </p>)}
        </div>
      </section>;
    }
    const customSection = preview?.document_sections?.find(
      (section) => normalizedSectionTitle(section.title) === key.slice("custom:".length),
    );
    return customSection
      ? <section key={`${key}-${index}`} className={sectionClass}>
        <h2 className="text-lg font-bold text-slate-900">{label}</h2>
        <DocumentBlockPreview block={customSection} />
      </section>
      : null;
  }

  return <div className="fixed inset-0 z-50 grid place-items-center bg-slate-950/50 p-4" role="presentation">
    <section
      aria-labelledby="curriculum-generation-title"
      aria-modal="true"
      className={generation || starting
        ? "flex max-h-[95vh] w-full max-w-7xl flex-col overflow-hidden rounded-2xl bg-white shadow-2xl"
        : "max-h-[min(90vh,760px)] w-full max-w-2xl overflow-y-auto rounded-2xl bg-white shadow-2xl"}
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

      <div className={generation || starting ? "grid min-h-0 flex-1 md:grid-cols-[19rem_minmax(0,1fr)]" : "space-y-5 px-5 py-5 sm:px-7"}>
        {!generation && !starting && <form className="space-y-4" onSubmit={(event) => void startGeneration(event)}>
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
          <fieldset className="space-y-2">
              <legend className="text-sm font-semibold text-slate-700">Course source preference</legend>
              <label className="flex cursor-pointer items-start gap-3 rounded-xl border border-slate-200 p-3 hover:border-indigo-300">
                <input
                  type="radio"
                  name="course-source-preference"
                  value="library_only"
                  checked={sourcePreference === "library_only"}
                  onChange={() => setSourcePreference("library_only")}
                  className="mt-1 accent-indigo-700"
                />
                <span>
                  <span className="block text-sm font-semibold text-slate-800">Course Library only</span>
                  <span className="mt-0.5 block text-xs leading-5 text-slate-600">
                    Use saved courses as-is. Every semester must already have at least one Course Library course.
                  </span>
                </span>
              </label>
              <label className="flex cursor-pointer items-start gap-3 rounded-xl border border-slate-200 p-3 hover:border-indigo-300">
                <input
                  type="radio"
                  name="course-source-preference"
                  value="library_with_ai"
                  checked={sourcePreference === "library_with_ai"}
                  onChange={() => setSourcePreference("library_with_ai")}
                  className="mt-1 accent-indigo-700"
                />
                <span>
                  <span className="block text-sm font-semibold text-slate-800">Course Library + AI for empty semesters</span>
                  <span className="mt-0.5 block text-xs leading-5 text-slate-600">
                    Keep saved courses unchanged; let AI propose courses only for semesters with no saved courses.
                  </span>
                </span>
              </label>
              <label className="flex cursor-pointer items-start gap-3 rounded-xl border border-slate-200 p-3 hover:border-indigo-300">
                <input
                  type="radio"
                  name="course-source-preference"
                  value="ai_only"
                  checked={sourcePreference === "ai_only"}
                  onChange={() => setSourcePreference("ai_only")}
                  className="mt-1 accent-indigo-700"
                />
                <span>
                  <span className="block text-sm font-semibold text-slate-800">AI-generated courses only</span>
                  <span className="mt-0.5 block text-xs leading-5 text-slate-600">
                    Generate new courses for every semester without using Course Library courses. AI suggestions are not saved to the Course Library.
                  </span>
                </span>
              </label>
            </fieldset>
          <label htmlFor="curriculum-generation-preferences" className="block text-sm font-semibold text-slate-700">
            Curriculum preferences (optional)
            <textarea
              id="curriculum-generation-preferences"
              className="form-input mt-1.5 min-h-28 w-full resize-y"
              value={generationPreferences}
              onChange={(event) => setGenerationPreferences(event.target.value)}
              maxLength={2000}
              placeholder="Describe what you want the curriculum to emphasize, such as practical labs, a particular subject area, or a preferred semester progression."
              rows={4}
            />
            <span className="mt-1 block text-xs font-normal text-slate-500">
              AI will use this guidance where it does not conflict with programme details or saved Course Library data. {generationPreferences.length}/2000
            </span>
          </label>
          <fieldset className="space-y-2">
            <legend className="text-sm font-semibold text-slate-700">Choose a curriculum layout</legend>
            <div className="grid gap-3 sm:grid-cols-[minmax(0,0.9fr)_minmax(0,1.1fr)]">
              <div className="space-y-2">
                {templateOptions.map((option) => (
                  <label
                    key={option.id}
                    className={`flex cursor-pointer items-center gap-3 rounded-xl border p-2 text-left transition focus-within:ring-2 focus-within:ring-indigo-300 ${
                      templateId === option.id
                        ? "border-indigo-600 bg-indigo-50/50 ring-2 ring-indigo-100"
                        : "border-slate-200 hover:border-indigo-300"
                    }`}
                  >
                    <input
                      className="sr-only"
                      type="radio"
                      name="curriculum-template"
                      value={option.id}
                      checked={templateId === option.id}
                      onChange={() => setTemplateId(option.id)}
                    />
                    <img src={option.image} alt="" className="h-14 w-[4.5rem] shrink-0 rounded border border-slate-200 object-cover" />
                    <span className="min-w-0">
                      <span className="block text-sm font-semibold text-slate-800">{option.name}</span>
                      <span className="mt-0.5 block text-xs leading-4 text-slate-600">{option.description}</span>
                    </span>
                  </label>
                ))}
              </div>
              <div aria-live="polite" className="min-w-0 rounded-xl border border-slate-200 bg-slate-50 p-3">
                <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">Template preview</p>
                <img
                  src={selectedTemplate.image}
                  alt={`${selectedTemplate.name} layout preview`}
                  className="mt-2 aspect-[4/3] w-full rounded-lg border border-slate-200 bg-white object-contain"
                />
                <p className="mt-2 text-sm font-semibold text-slate-800">{selectedTemplate.name}</p>
                <p className="mt-0.5 text-xs leading-4 text-slate-600">{selectedTemplate.description}</p>
              </div>
            </div>
            <p className="text-xs leading-5 text-slate-500">
              If you upload a sample PDF, its page size and styling take precedence. The selected built-in layout is used otherwise.
            </p>
          </fieldset>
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
          <p className="text-xs leading-5 text-slate-600">
            The export includes 10 AI-generated illustrations for the cover, running header, and relevant curriculum sections. Image generation uses additional Gemini quota.
          </p>
          <p className="rounded-lg bg-amber-50 px-3 py-2 text-xs leading-5 text-amber-900">
            {sourcePreference === "library_only"
              ? "Only saved Course Library courses will be used. Generation will stop if any semester has no saved course."
              : sourcePreference === "library_with_ai"
                ? "Saved Course Library courses stay unchanged. AI fills only empty semesters; its proposed courses are not added to the library and should be reviewed."
                : "Course Library entries will be ignored. AI will propose courses for every semester; these courses are not added to the library and should be reviewed."}{" "}
            Missing textbook/reference data will be identified, not fabricated.
          </p>
          <button type="submit" disabled={!programmeId || programmes.length === 0 || starting} className="inline-flex w-full items-center justify-center gap-2 rounded-xl bg-navy px-4 py-3 text-sm font-semibold text-white hover:bg-[#102f5e] disabled:cursor-not-allowed disabled:opacity-50">
            {starting ? <LoaderCircle size={16} className="animate-spin" /> : <Sparkles size={16} />}
            {starting ? "Starting generation…" : "Generate complete curriculum"}
          </button>
          {programmes.length === 0 && <p className="text-sm text-rose-700">Create an active programme before generating.</p>}
        </form>}

        {(generation || starting) && <>
          <aside className="min-h-0 space-y-4 overflow-y-auto border-b border-slate-200 bg-white p-4 sm:p-5 md:border-b-0 md:border-r">
            <div className={`flex items-start gap-3 rounded-xl border p-4 ${generation?.status === "failed" ? "border-rose-200 bg-rose-50" : generation?.status === "completed" ? "border-emerald-200 bg-emerald-50" : "border-indigo-100 bg-indigo-50/60"}`}>
              {generation?.status === "completed"
                ? <CheckCircle2 size={20} className="mt-0.5 shrink-0 text-emerald-600" />
                : generation?.status === "failed"
                  ? <CircleAlert size={20} className="mt-0.5 shrink-0 text-rose-700" />
                  : <LoaderCircle size={20} className="mt-0.5 shrink-0 animate-spin text-indigo-700" />}
              <div className="min-w-0">
                <p className="font-semibold text-slate-900">
                  {generation?.status === "completed" ? "Curriculum generation complete" : generation?.status === "failed" ? "Curriculum generation failed" : "Generating the complete curriculum"}
                </p>
                <p className={`mt-1 text-sm leading-5 ${generation?.status === "failed" ? "text-rose-800" : "text-slate-600"}`}>
                  {generation?.status === "failed"
                    ? generation.failure_reason ?? "Generation failed without an error message. Check the backend logs and try again."
                    : progress?.message ?? "Starting generation and preparing your live preview…"}
                </p>
                {progress && <p className="mt-2 text-xs font-medium text-slate-500">
                  {progress.stage === "generating_illustrations"
                    ? progress.message
                    : `${progress.completed_semesters} of ${progress.total_semesters} semesters ready${progress.current_semester ? ` · working on Semester ${progress.current_semester}` : ""}`}
                </p>}
                {progress?.streamed_text && <p aria-live="polite" className="mt-3 max-h-24 overflow-y-auto rounded-lg border border-indigo-100 bg-white/80 p-2 text-xs leading-5 text-slate-700">
                  {getStreamedCurriculumText(progress.streamed_text) || "Gemini is streaming curriculum content…"}
                </p>}
              </div>
            </div>
            {generation?.warnings.map((warning, index) => <p
              key={`${index}-${warning}`}
              role="status"
              className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-sm leading-5 text-amber-900"
            >
              {warning}
            </p>)}

            <div>
              <div className="mb-1 flex justify-between text-xs font-medium text-slate-600">
                <span>Generation progress</span>
                <span>{progressPercent}%</span>
              </div>
              <div
                role="progressbar"
                aria-label="Curriculum generation progress"
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={progressPercent}
                className="h-2 overflow-hidden rounded-full bg-slate-100"
              >
                <div className="h-full rounded-full bg-indigo-600 transition-all duration-500" style={{ width: `${progressPercent}%` }} />
              </div>
            </div>

            <div className="grid grid-cols-2 gap-2 text-center">
              <div className="rounded-lg bg-slate-50 p-3">
                <p className="text-lg font-bold text-slate-900">{previewSemesters.length}{progress ? `/${progress.total_semesters}` : ""}</p>
                <p className="text-xs text-slate-500">Semesters ready</p>
              </div>
              <div className="rounded-lg bg-slate-50 p-3">
                <p className="text-lg font-bold text-slate-900">{previewCourseCount}</p>
                <p className="text-xs text-slate-500">Courses previewed</p>
              </div>
            </div>

            {aiGeneratedCourseCount > 0 && <p role="status" className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs leading-5 text-amber-900">
              {aiGeneratedCourseCount} AI-proposed course{aiGeneratedCourseCount === 1 ? "" : "s"} need review and are not added to the Course Library.
            </p>}

            {error && <p role="alert" className="rounded-lg bg-rose-50 px-3 py-2 text-sm text-rose-800">{error}</p>}

            {generation?.status === "completed" && <div className="flex flex-col gap-2">
              <button type="button" onClick={() => void download("pdf")} disabled={downloadBusy !== null} className="inline-flex items-center justify-center gap-2 rounded-lg bg-navy px-4 py-2.5 text-sm font-semibold text-white disabled:opacity-50">
                {downloadBusy === "pdf" ? <LoaderCircle size={15} className="animate-spin" /> : <Download size={15} />}Download complete PDF
              </button>
              <button type="button" onClick={() => void download("docx")} disabled={downloadBusy !== null} className="inline-flex items-center justify-center gap-2 rounded-lg border border-slate-300 px-4 py-2.5 text-sm font-semibold text-slate-700 disabled:opacity-50">
                {downloadBusy === "docx" ? <LoaderCircle size={15} className="animate-spin" /> : <Download size={15} />}Download complete Word
              </button>
              <button type="button" onClick={() => void saveToLibrary()} disabled={saving || savedToLibrary} className="inline-flex items-center justify-center gap-2 rounded-lg border border-slate-300 px-4 py-2.5 text-sm font-semibold text-slate-700 disabled:opacity-50">
                {savedToLibrary ? <CheckCircle2 size={15} /> : saving ? <LoaderCircle size={15} className="animate-spin" /> : <FileText size={15} />}
                {savedToLibrary ? "Saved to Curriculum Library" : "Save draft to library"}
              </button>
              <button type="button" onClick={() => { setGeneration(null); setSampleFile(null); setSavedToLibrary(false); setError(""); }} className="rounded-lg px-3 py-2 text-sm font-semibold text-slate-600 hover:bg-slate-100">Start another</button>
            </div>}

            {generation?.status === "failed" && <button type="button" onClick={() => { setGeneration(null); setError(""); }} className="rounded-lg border border-slate-300 px-3 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-50">Try again</button>}
          </aside>

          <main className="min-h-0 overflow-y-auto bg-slate-100 p-4 sm:p-7" aria-label="Live curriculum document preview">
            <article aria-live="polite" className="mx-auto min-h-full max-w-4xl bg-white px-6 py-8 shadow-sm sm:px-12 sm:py-12">
              <header className="border-b-2 border-slate-800 pb-6 text-center">
                <p className="text-xs font-semibold uppercase tracking-[0.18em] text-slate-500">{selectedProgramme?.university_name ?? "University"}</p>
                <h1 className="mt-4 text-2xl font-bold text-slate-900 sm:text-3xl">{selectedProgramme?.name ?? "Curriculum"}</h1>
                <p className="mt-2 text-sm font-medium text-slate-600">Programme Curriculum · {selectedProgramme?.academic_year ?? ""}</p>
                <p className="mt-3 text-xs text-slate-400">{selectedTemplate.name} layout preview</p>
              </header>

              {generationInProgress && !preview && <p className="mt-8 rounded-lg border border-dashed border-slate-300 p-4 text-sm text-slate-500">The document preview will fill in as the sample structure and semester content are analysed and generated.</p>}
              {documentSectionOrder.map(renderDocumentSection)}
              {previewSemesters.length === 0 && <div className="mt-8 space-y-3">
                <div className="h-4 w-3/4 animate-pulse rounded bg-slate-100" />
                <div className="h-4 w-full animate-pulse rounded bg-slate-100" />
                <div className="h-4 w-5/6 animate-pulse rounded bg-slate-100" />
              </div>}

              {generation?.status === "completed" && <p className="mt-10 border-t border-slate-200 pt-4 text-center text-xs text-slate-400">Generation complete · Download the PDF or Word file for the formatted document.</p>}
            </article>
          </main>
        </>}
        {!generation && !starting && error && <p role="alert" className="rounded-lg bg-rose-50 px-3 py-2 text-sm text-rose-800">{error}</p>}
      </div>
      {(generation || starting) && <form onSubmit={(event) => void sendChange(event)} className="border-t border-indigo-100 bg-white p-3 sm:px-5 sm:py-4">
        <div className="rounded-xl border border-indigo-100 bg-indigo-50/50 p-3">
          <label htmlFor="curriculum-change-request" className="flex items-center gap-2 text-sm font-semibold text-slate-800">
            <Sparkles size={16} className="text-indigo-600" />
            Ask for changes (optional)
          </label>
          <p className="mt-1 text-xs text-slate-600">Describe a specific curriculum change. Unchanged content will be preserved.</p>
          <div className="mt-2 flex gap-2">
            <input
              id="curriculum-change-request"
              className="form-input min-w-0 flex-1"
              value={changeRequest}
              onChange={(event) => setChangeRequest(event.target.value)}
              maxLength={2000}
              placeholder="e.g. Add an Artificial Intelligence subject in Semester 5, or change a course to 4 credits"
              disabled={sendingChange}
            />
            <button
              type="submit"
              disabled={!generation || !changeRequest.trim() || sendingChange}
              className="inline-flex shrink-0 items-center justify-center gap-2 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-700 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {sendingChange ? <LoaderCircle size={16} className="animate-spin" /> : <Send size={16} />}
              <span className="hidden sm:inline">{sendingChange ? "Updating…" : "Send"}</span>
            </button>
          </div>
        </div>
      </form>}
    </section>
  </div>;
}
