import { FormEvent, useCallback, useEffect, useMemo, useState } from "react";
import { RefreshCw, SlidersHorizontal, Trash2 } from "lucide-react";
import axios from "axios";
import api from "../api/client";
import PortalLayout from "../components/PortalLayout";
import type {
  CourseCatalogueRow,
  CourseLibraryDetail,
  CreditTableRow,
  CreditTableSource,
} from "../types";

type Level = "ug" | "pg";
type TableView = "limits" | "distribution";
const semesterLabels = ["I", "II", "III", "IV", "V", "VI"];
const semesterDistribution = [
  { category: "Core (CC)", creditsPerPaper: 4, ltpPerPaper: [3, 1, 0], papers: [2, 2, 2, 3, 3, 3] },
  { category: "Minor (MI)", creditsPerPaper: 4, ltpPerPaper: [3, 1, 0], papers: [0, 1, 1, 1, 1, 2] },
  { category: "Multidisciplinary (MDC)", creditsPerPaper: 3, ltpPerPaper: [3, 0, 2], papers: [1, 1, 1, 0, 0, 0] },
  { category: "AEC", creditsPerPaper: 3, ltpPerPaper: [3, 0, 0], papers: [2, 2, 0, 0, 0, 0] },
  { category: "SEC", creditsPerPaper: 3, ltpPerPaper: [1, 0, 4], papers: [0, 0, 1, 1, 1, 0] },
  { category: "VAC", creditsPerPaper: 3, ltpPerPaper: [2, 0, 1], papers: [1, 1, 0, 0, 0, 0] },
  { category: "Internship (INT)", creditsPerPaper: 4, ltpPerPaper: [0, 0, 8], papers: [0, 0, 0, 0, 0, 1] },
];
function normalizeCourseCategory(category: string): string | null {
  const normalized = category.toLowerCase().replace(/[^a-z0-9]/g, "");
  if (normalized === "cc" || normalized.includes("core")) return "core";
  if (normalized === "mi" || normalized.includes("minor")) return "minor";
  if (normalized.includes("mdc") || normalized.includes("multidisciplinary")) return "mdc";
  if (normalized.includes("aec") || normalized.includes("abilityenhancement")) return "aec";
  if (normalized === "sec" || normalized.includes("skillenhancement")) return "sec";
  if (normalized === "vac" || normalized.includes("valueadded")) return "vac";
  if (
    normalized === "int" ||
    normalized.includes("internship") ||
    normalized.includes("project") ||
    normalized.includes("research")
  ) return "internship";
  return null;
}
const broadCategoryLabels: Record<string, string> = {
  Major: "Major (Core)",
  Minor: "Minor Stream",
  "Ability Enhancement": "Ability Enhancement Courses (AEC)",
  "Skill-Based": "Skill Enhancement Courses (SEC)",
  "Value-Added": "Value Added Courses common for all UG",
  "Research Project": "Research Project / Dissertation",
};
const errorMessage = (reason: unknown) => {
  if (!axios.isAxiosError(reason)) return "The request could not be completed.";
  const detail: unknown = reason.response?.data?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) return detail.map((item) => typeof item === "object" && item !== null && "msg" in item ? String(item.msg) : String(item)).join("; ");
  return "The request could not be completed.";
};
const format = (value: string | null) => value === null ? "—" : `${value} cr`;
const sumCredits = (values: number[]) =>
  values.reduce((total, credits) => total + Math.round(credits * 100), 0) / 100;

function Source({ source, onRemove }: { source: CreditTableSource | null; onRemove: (id: string) => void }) {
  if (!source?.manual) return null;
  const overrideId = source.override_id;
  return <span className="inline-flex items-center gap-1"><span className="rounded-full bg-violet-100 px-2 py-1 text-[10px] font-bold uppercase text-violet-800">Manual</span>{overrideId && <button aria-label="Remove manual override" title="Remove override" className="text-rose-600 hover:text-rose-800" onClick={() => onRemove(overrideId)}><Trash2 size={13} /></button>}</span>;
}

export default function CreditTablePage() {
  const [level, setLevel] = useState<Level>("ug");
  const [durationYears, setDurationYears] = useState<3 | 4>(3);
  const [tableView, setTableView] = useState<TableView>("limits");
  const [rows, setRows] = useState<CreditTableRow[]>([]);
  const [courseLibrary, setCourseLibrary] = useState<CourseCatalogueRow[]>([]);
  const [selectedProgrammeId, setSelectedProgrammeId] = useState("");
  const [selectedLibraryDetail, setSelectedLibraryDetail] = useState<CourseLibraryDetail | null>(null);
  const [selectedCategoryKey, setSelectedCategoryKey] = useState("");
  const [fetchingCategory, setFetchingCategory] = useState(false);
  const [category, setCategory] = useState("");
  const [semester, setSemester] = useState(1);
  const [value, setValue] = useState("");
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const supportsSemesterDistribution = level === "ug" && durationYears === 3;
  const overrideCategories = useMemo(
    () => Array.from(new Set(rows.flatMap((row) => row.scope_type === "category" && row.category ? [row.category] : []))),
    [rows],
  );
  const availableSemesters = Array.from({ length: durationYears * 2 }, (_, index) => index + 1);
  const matchingLibraryProgrammes = useMemo(
    () => courseLibrary.filter(
      (course) =>
        course.course_level.toLowerCase() === level &&
        Number(course.duration_years) === durationYears,
    ),
    [courseLibrary, durationYears, level],
  );
  const selectedCategoryPapers = useMemo(
    () =>
      (selectedLibraryDetail?.papers ?? []).filter(
        (paper) => normalizeCourseCategory(paper.category) === selectedCategoryKey,
      ),
    [selectedCategoryKey, selectedLibraryDetail],
  );
  const categorySemesterCredits = useMemo(
    () =>
      semesterDistribution.map((distributionRow) =>
        distributionRow.papers.map((paperCount, semesterIndex) => {
          const categoryKey = normalizeCourseCategory(distributionRow.category);
          const override = rows.find(
            (row) =>
              row.scope_type === "category" &&
              row.semester === semesterIndex + 1 &&
              row.category !== null &&
              normalizeCourseCategory(row.category) === categoryKey &&
              row.maximum_source?.manual &&
              row.maximum !== null,
          );
          return (
            paperCount * distributionRow.creditsPerPaper +
            (override ? Number(override.maximum) : 0)
          );
        }),
      ),
    [rows],
  );
  const semesterTotals = semesterLabels.map((_, semesterIndex) =>
    sumCredits(categorySemesterCredits.map((credits) => credits[semesterIndex])),
  );
  const semesterLtpTotals = semesterLabels.map((_, semesterIndex) =>
    semesterDistribution.reduce<[number, number, number]>(
      (total, row) => [
        total[0] + row.ltpPerPaper[0] * row.papers[semesterIndex],
        total[1] + row.ltpPerPaper[1] * row.papers[semesterIndex],
        total[2] + row.ltpPerPaper[2] * row.papers[semesterIndex],
      ],
      [0, 0, 0],
      ),
  );
  const totalDistributionCredits = sumCredits(semesterTotals);

  const loadTable = useCallback(async () => {
    setLoading(true);
    try {
      const { data } = await api.get<{ rows: CreditTableRow[] }>("/credit-table", { params: { programme_level: level, duration_years: durationYears, table_view: tableView } });
      setRows(data.rows);
      const categories = Array.from(new Set(data.rows.flatMap((row) => row.scope_type === "category" && row.category ? [row.category] : [])));
      setCategory((current) => categories.includes(current) ? current : categories[0] ?? "");
      setError("");
    } catch (reason) { setError(errorMessage(reason)); }
    finally { setLoading(false); }
  }, [durationYears, level, tableView]);

  useEffect(() => {
    setSemester((current) => Math.min(current, durationYears * 2));
  }, [durationYears]);

  useEffect(() => {
    let active = true;
    async function loadCourseLibrary() {
      try {
        const { data } = await api.get<CourseCatalogueRow[]>("/courses/library");
        if (active) {
          setCourseLibrary(data);
        }
      } catch (reason) {
        if (active) setError(errorMessage(reason));
      }
    }
    void loadCourseLibrary();
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    setSelectedProgrammeId((current) =>
      matchingLibraryProgrammes.some((programme) => programme.programme_id === current)
        ? current
        : matchingLibraryProgrammes[0]?.programme_id ?? "",
    );
  }, [matchingLibraryProgrammes]);

  useEffect(() => {
    if (!selectedProgrammeId) {
      setSelectedLibraryDetail(null);
      return;
    }
    let active = true;
    setSelectedLibraryDetail(null);
    async function loadSelectedLibrary() {
      try {
        const { data } = await api.get<CourseLibraryDetail>(
          `/courses/library/${selectedProgrammeId}`,
        );
        if (active) {
          setSelectedLibraryDetail(data);
        }
      } catch (reason) {
        if (active) {
          setSelectedLibraryDetail(null);
          setError(errorMessage(reason));
        }
      }
    }
    void loadSelectedLibrary();
    const timer = window.setInterval(() => void loadSelectedLibrary(), 10000);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [selectedProgrammeId]);

  useEffect(() => { void loadTable(); }, [loadTable]);
  useEffect(() => {
    const timer = window.setInterval(() => { void loadTable(); }, 10000);
    return () => window.clearInterval(timer);
  }, [loadTable]);
  async function saveOverride(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await api.put("/credit-table/overrides", {
        programme_level: level,
        table_view: tableView,
        scope_type: "category",
        category: category.trim(),
        semester,
        limit_type: "maximum",
        value: Number(value),
      });
      setNotice(
        tableView === "distribution"
          ? `Added ${value} credits to ${category} in Semester ${semester}.`
          : `Manual maximum saved for ${category} in Semester ${semester}.`,
      );
      setValue("");
      await loadTable();
    } catch (reason) { setError(errorMessage(reason)); }
    finally { setBusy(false); }
  }

  async function fetchCategoryPapers(categoryName: string) {
    const categoryKey = normalizeCourseCategory(categoryName);
    if (!selectedProgrammeId || !categoryKey) return;
    setSelectedCategoryKey(categoryKey);
    setFetchingCategory(true);
    setError("");
    try {
      const { data } = await api.get<CourseLibraryDetail>(
        `/courses/library/${selectedProgrammeId}`,
      );
      setSelectedLibraryDetail(data);
    } catch (reason) {
      setError(errorMessage(reason));
    } finally {
      setFetchingCategory(false);
    }
  }

  async function deleteOverride(id: string) {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await api.delete(`/credit-table/overrides/${id}`);
      setNotice(tableView === "distribution" ? "Added credits reverted." : "Manual maximum removed.");
      await loadTable();
    } catch (reason) { setError(errorMessage(reason)); }
    finally { setBusy(false); }
  }

  return <PortalLayout role="admin">
    <div className="flex flex-wrap items-end justify-between gap-4"><div><p className="text-sm font-medium text-navy">STEP 2 · DERIVED CREDIT LIMITS</p><h1 className="mt-2 text-[30px] font-bold tracking-tight text-ink">Credit Table</h1><p className="mt-2 max-w-3xl text-sm text-slate-500">Minimum credits are extracted from regulation tables. Enter maximum credits manually for each broad course category.</p></div><div className="flex items-center gap-2"><label className="text-xs font-semibold text-slate-500">Programme level<select value={level} onChange={(event) => { setLevel(event.target.value as Level); setTableView("limits"); }} className="form-input ml-2 min-w-24"><option value="ug">UG</option><option value="pg">PG</option></select></label><button aria-label="Refresh credit table" onClick={() => void loadTable()} className="rounded-lg border p-2 text-slate-600"><RefreshCw size={17} /></button></div></div>
    {notice && <div role="status" className="mt-5 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-800">{notice}</div>}
    {error && <div role="alert" className="mt-5 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700">{error}</div>}
    <section className="mt-6 overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-card">
      <div className="border-b border-slate-100 px-5 py-4"><div className="flex flex-wrap items-center justify-between gap-3"><h2 className="font-bold text-ink">{tableView === "distribution" && supportsSemesterDistribution ? "Semester-wise paper count and credit distribution · 3-year UG" : `${durationYears}-year full degree · ${level.toUpperCase()}`}</h2><div className="flex flex-wrap items-center gap-3"><div className="inline-flex rounded-lg bg-slate-100 p-1" role="group" aria-label="Degree duration"><button type="button" aria-pressed={durationYears === 3} onClick={() => { setDurationYears(3); setTableView("limits"); }} className={`rounded-md px-3 py-2 text-sm font-semibold ${durationYears === 3 ? "bg-white text-navy shadow-sm" : "text-slate-600"}`}>3-year full degree</button><button type="button" aria-pressed={durationYears === 4} onClick={() => { setDurationYears(4); setTableView("limits"); }} className={`rounded-md px-3 py-2 text-sm font-semibold ${durationYears === 4 ? "bg-white text-navy shadow-sm" : "text-slate-600"}`}>4-year full degree</button></div><div className="inline-flex rounded-lg bg-slate-100 p-1" role="group" aria-label="Credit table view"><button type="button" aria-pressed={tableView === "limits"} onClick={() => setTableView("limits")} className={`rounded-md px-3 py-2 text-sm font-semibold ${tableView === "limits" ? "bg-white text-navy shadow-sm" : "text-slate-600"}`}>Credit limits</button><button type="button" aria-pressed={tableView === "distribution"} disabled={!supportsSemesterDistribution} title={supportsSemesterDistribution ? undefined : "Semester-wise distribution is available for 3-year UG"} onClick={() => setTableView("distribution")} className={`rounded-md px-3 py-2 text-sm font-semibold disabled:cursor-not-allowed disabled:opacity-50 ${tableView === "distribution" && supportsSemesterDistribution ? "bg-white text-navy shadow-sm" : "text-slate-600"}`}>Sem-wise distribution</button></div></div></div>{!supportsSemesterDistribution && <p className="mt-2 text-xs text-slate-500">Semester-wise distribution is available for 3-year UG.</p>}</div>
      {tableView === "distribution" && supportsSemesterDistribution ? (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[1500px] border-collapse text-left text-sm">
            <thead className="bg-slate-50 text-xs uppercase tracking-wide text-slate-500">
              <tr>
                <th scope="col" rowSpan={2} className="border border-slate-200 px-4 py-3">
                  Course category
                </th>
                {semesterLabels.map((semester) => (
                  <th scope="colgroup" key={semester} colSpan={4} className="border border-slate-200 px-4 py-3 text-center">
                    Sem {semester}
                  </th>
                ))}
                <th scope="col" rowSpan={2} className="border border-slate-200 px-4 py-3">
                  Total credits
                </th>
              </tr>
              <tr>
                {semesterLabels.map((semester) => (
                  <th
                    scope="col"
                    key={`${semester}-credits`}
                    className="border border-slate-200 px-3 py-2"
                  >
                    Credits
                  </th>
                )).flatMap((creditsHeader, index) => [
                  creditsHeader,
                  <th scope="col" key={`${semesterLabels[index]}-l`} className="border border-slate-200 px-3 py-2">L (hrs)</th>,
                  <th scope="col" key={`${semesterLabels[index]}-t`} className="border border-slate-200 px-3 py-2">T (hrs)</th>,
                  <th scope="col" key={`${semesterLabels[index]}-p`} className="border border-slate-200 px-3 py-2">P (hrs)</th>,
                ])}
              </tr>
            </thead>
            <tbody>
              {semesterDistribution.map((row, rowIndex) => {
                const rowSemesterCredits = categorySemesterCredits[rowIndex];
                const totalCredits = sumCredits(rowSemesterCredits);
                return (
                  <tr key={row.category}>
                    <th scope="row" className="border border-slate-200 px-4 py-3 font-semibold text-slate-800">
                      <button
                        type="button"
                        onClick={() => void fetchCategoryPapers(row.category)}
                        disabled={!selectedProgrammeId || fetchingCategory}
                        aria-expanded={selectedCategoryKey === normalizeCourseCategory(row.category)}
                        className="text-left text-[#103b83] underline-offset-2 hover:underline disabled:cursor-not-allowed disabled:text-slate-400"
                      >
                        {row.category}
                      </button>
                    </th>
                    {row.papers.flatMap((paperCount, index) => {
                      const categoryKey = normalizeCourseCategory(row.category);
                      const override = rows.find(
                        (item) =>
                          item.scope_type === "category" &&
                          item.semester === index + 1 &&
                          item.category !== null &&
                          normalizeCourseCategory(item.category) === categoryKey &&
                          item.maximum_source?.manual,
                      );
                      const overrideId = override?.maximum_source?.override_id;
                      return [
                        rowSemesterCredits[index],
                        ...row.ltpPerPaper.map((hours) => hours * paperCount),
                      ].map((value, valueIndex) => (
                        <td
                          key={`${index}-${valueIndex}`}
                          className="border border-slate-200 px-3 py-3"
                        >
                          {value}
                          {valueIndex === 0 && overrideId && (
                            <button
                              type="button"
                              aria-label={`Revert added credits for ${row.category}, Semester ${index + 1}`}
                              title="Revert added credits"
                              className="ml-1 inline-flex text-rose-600 hover:text-rose-800"
                              onClick={() => void deleteOverride(overrideId)}
                            >
                              <Trash2 size={13} />
                            </button>
                          )}
                        </td>
                      ));
                    })}
                    <td className="border border-slate-200 px-4 py-3">{totalCredits}</td>
                  </tr>
                );
              })}
              {selectedCategoryKey && (
                <tr>
                  <td colSpan={26} className="border border-slate-200 bg-blue-50/50 p-4">
                    <h3 className="font-semibold text-slate-800">
                      {semesterDistribution.find(
                        (row) => normalizeCourseCategory(row.category) === selectedCategoryKey,
                      )?.category} papers in {selectedLibraryDetail?.course_name}
                    </h3>
                    {fetchingCategory ? (
                      <p role="status" className="mt-2 text-sm text-slate-500">
                        Fetching category papers…
                      </p>
                    ) : selectedCategoryPapers.length ? (
                      <div className="mt-3 overflow-x-auto">
                        <table className="w-full min-w-[700px] text-left text-xs">
                          <thead className="bg-white text-slate-500">
                            <tr>
                              <th className="border border-slate-200 px-3 py-2">Semester</th>
                              <th className="border border-slate-200 px-3 py-2">Paper code</th>
                              <th className="border border-slate-200 px-3 py-2">Paper title</th>
                              <th className="border border-slate-200 px-3 py-2">L (hrs)</th>
                              <th className="border border-slate-200 px-3 py-2">T (hrs)</th>
                              <th className="border border-slate-200 px-3 py-2">P (hrs)</th>
                              <th className="border border-slate-200 px-3 py-2">Credits</th>
                            </tr>
                          </thead>
                          <tbody className="bg-white">
                            {selectedCategoryPapers
                              .slice()
                              .sort((a, b) => a.semester - b.semester || a.paper_code.localeCompare(b.paper_code))
                              .map((paper) => (
                                <tr key={paper.id ?? paper.paper_code}>
                                  <td className="border border-slate-200 px-3 py-2">{paper.semester}</td>
                                  <td className="border border-slate-200 px-3 py-2">{paper.paper_code}</td>
                                  <td className="border border-slate-200 px-3 py-2">{paper.paper_title}</td>
                                  <td className="border border-slate-200 px-3 py-2">{paper.lecture_hours}</td>
                                  <td className="border border-slate-200 px-3 py-2">{paper.tutorial_hours}</td>
                                  <td className="border border-slate-200 px-3 py-2">{paper.practical_hours}</td>
                                  <td className="border border-slate-200 px-3 py-2">{paper.credits}</td>
                                </tr>
                              ))}
                          </tbody>
                        </table>
                      </div>
                    ) : (
                      <p className="mt-2 text-sm text-slate-500">
                        No papers in this category for the selected programme.
                      </p>
                    )}
                  </td>
                </tr>
              )}
              <tr className="bg-slate-50 font-bold text-ink">
                <th scope="row" className="border border-slate-200 px-4 py-3">
                  Semester total
                </th>
                {semesterTotals.flatMap((credits, index) =>
                  [credits, ...semesterLtpTotals[index]].map((value, valueIndex) => (
                    <td
                      key={`${index}-${valueIndex}`}
                      className="border border-slate-200 px-3 py-3"
                    >
                      {value}
                    </td>
                  )),
                )}
                <td className="border border-slate-200 px-4 py-3">{totalDistributionCredits}</td>
              </tr>
            </tbody>
          </table>
        </div>
      ) : <div className="overflow-x-auto"><table className="w-full min-w-[760px] text-left text-sm"><thead className="bg-slate-50 text-xs uppercase tracking-wide text-slate-500"><tr><th className="px-5 py-3">Broad category of course</th><th className="px-4 py-3">Semester</th><th className="px-4 py-3">Minimum credit</th><th className="px-4 py-3">Maximum credit</th></tr></thead><tbody className="divide-y divide-slate-100">{rows.map((row) => <tr key={`${row.scope_type}:${row.category ?? "total"}:${row.semester ?? "all"}`}><td className="px-5 py-4 font-semibold text-slate-800">{row.scope_type === "total" ? "Total" : row.category ? broadCategoryLabels[row.category] ?? row.category : ""}</td><td className="px-4 py-4">{row.scope_type === "total" ? "—" : row.semester === null ? "All semesters" : `Semester ${row.semester}`}</td><td className="px-4 py-4">{row.credit_value === "—" ? "—" : row.credit_value ? `${row.credit_value} cr` : "—"}</td><td className="px-4 py-4">{row.scope_type === "total" ? "—" : <><div>{format(row.maximum)}</div><div className="mt-1"><Source source={row.maximum_source} onRemove={(id) => void deleteOverride(id)} /></div></>}</td></tr>)}
        {!rows.length && <tr><td colSpan={4} className="px-5 py-12 text-center text-sm text-slate-500">{loading ? "Loading credit limits…" : "No broad course-category credit table is available for this level."}</td></tr>}</tbody></table></div>}
    </section>
    <section className="mt-6 rounded-2xl border border-slate-200 bg-white p-5 shadow-card">
      <h2 className="flex items-center gap-2 font-bold text-ink"><SlidersHorizontal size={17} />Add or update a manual override</h2>
      <form onSubmit={(event) => void saveOverride(event)} className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
        <label className="text-xs font-semibold text-slate-600">Broad category of course<select required value={category} onChange={(event) => setCategory(event.target.value)} className="form-input mt-1" disabled={!overrideCategories.length}>{overrideCategories.map((rowCategory) => <option key={rowCategory} value={rowCategory}>{broadCategoryLabels[rowCategory] ?? rowCategory}</option>)}</select></label>
        <label className="text-xs font-semibold text-slate-600">Semester<select required value={semester} onChange={(event) => setSemester(Number(event.target.value))} className="form-input mt-1">{availableSemesters.map((semesterNumber) => <option key={semesterNumber} value={semesterNumber}>Semester {semesterNumber}</option>)}</select></label>
        <label className="text-xs font-semibold text-slate-600">{tableView === "distribution" ? "Adjustment" : "Limit type"}<select value="maximum" className="form-input mt-1" disabled><option value="maximum">{tableView === "distribution" ? "Add to existing" : "Maximum"}</option></select></label>
        <label className="text-xs font-semibold text-slate-600">{tableView === "distribution" ? "Additional credits" : "Credits"}<input required type="number" min="0" max="100000" step="0.01" value={value} onChange={(event) => setValue(event.target.value)} className="form-input mt-1" /></label>
        <button disabled={busy || !overrideCategories.length || !category} className="self-end rounded-xl bg-navy px-4 py-2.5 text-sm font-semibold text-white disabled:opacity-50">{busy ? "Saving…" : "Save override"}</button>
      </form>
    </section>
  </PortalLayout>;
}
