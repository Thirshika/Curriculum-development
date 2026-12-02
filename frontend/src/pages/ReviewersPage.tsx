import { FormEvent, useCallback, useEffect, useState } from "react";
import { Check, Edit3, Eye, EyeOff, KeyRound, Search, ShieldCheck, Trash2, UserPlus, UsersRound, X } from "lucide-react";
import axios from "axios";
import api from "../api/client";
import PortalLayout from "../components/PortalLayout";
import type { College, Reviewer, University } from "../types";

type OneTimeReviewerPassword = {
  reviewerId: string;
  fullName: string;
  username: string;
  password: string;
};

function PasswordField({
  label,
  value,
  onChange,
  autoComplete = "new-password",
  required = true,
  minLength = 12,
  maxLength = 128,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  autoComplete?: string;
  required?: boolean;
  minLength?: number;
  maxLength?: number;
}) {
  const [visible, setVisible] = useState(false);
  return <label className="text-sm font-medium text-slate-700">
    {label}
    <span className="relative mt-2 block">
      <input
        className="form-input pr-11"
        type={visible ? "text" : "password"}
        autoComplete={autoComplete}
        required={required}
        minLength={minLength}
        maxLength={maxLength}
        value={value}
        onChange={(event) => onChange(event.currentTarget.value)}
      />
      <button
        type="button"
        onClick={() => setVisible((current) => !current)}
        aria-label={`${visible ? "Hide" : "Show"} ${label.toLowerCase()}`}
        aria-pressed={visible}
        className="absolute inset-y-0 right-0 inline-flex w-10 items-center justify-center rounded-r-lg text-slate-500 hover:bg-slate-100 hover:text-slate-800"
      >
        {visible ? <EyeOff size={17} /> : <Eye size={17} />}
      </button>
    </span>
  </label>;
}

function getErrorMessage(error: unknown) {
  if (axios.isAxiosError(error)) return error.response?.data?.detail ?? "The request could not be completed.";
  return "The request could not be completed.";
}

export default function ReviewersPage() {
  const [reviewers, setReviewers] = useState<Reviewer[]>([]);
  const [universities, setUniversities] = useState<University[]>([]);
  const [colleges, setColleges] = useState<College[]>([]);
  const [searchText, setSearchText] = useState("");
  const [search, setSearch] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [oneTimePassword, setOneTimePassword] = useState<OneTimeReviewerPassword | null>(null);
  const [formOpen, setFormOpen] = useState(false);
  const [saving, setSaving] = useState(false);
  const [deletingReviewerId, setDeletingReviewerId] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [universityId, setUniversityId] = useState("");
  const [collegeId, setCollegeId] = useState("");
  const [editingReviewer, setEditingReviewer] = useState<Reviewer | null>(null);
  const [resettingReviewer, setResettingReviewer] = useState<Reviewer | null>(null);
  const [resetPasswordValue, setResetPasswordValue] = useState("");
  const [confirmResetPassword, setConfirmResetPassword] = useState("");
  const [editName, setEditName] = useState("");
  const [editEmail, setEditEmail] = useState("");

  const loadReviewers = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const { data } = await api.get<Reviewer[]>("/reviewers", { params: { search: search || undefined, limit: 100 } });
      setReviewers(data);
    } catch (reason) {
      setError(getErrorMessage(reason));
    } finally {
      setLoading(false);
    }
  }, [search]);

  const loadUniversities = useCallback(async () => {
    try {
      const { data } = await api.get<University[]>("/universities", { params: { limit: 100 } });
      setUniversities(data);
      setUniversityId((current) => data.some((item) => item.id === current && item.status === "active")
        ? current
        : data.find((item) => item.status === "active")?.id ?? "");
    } catch (reason) {
      setError(getErrorMessage(reason));
    }
  }, []);

  useEffect(() => { void loadReviewers(); }, [loadReviewers]);
  useEffect(() => { void loadUniversities(); }, [loadUniversities]);
  useEffect(() => {
    const timeout = window.setTimeout(() => setSearch(searchText.trim()), 250);
    return () => window.clearTimeout(timeout);
  }, [searchText]);
  useEffect(() => {
    api.get<College[]>("/colleges", { params: { limit: 100, status: "active" } })
      .then(({ data }) => setColleges(data))
      .catch((reason: unknown) => setError(getErrorMessage(reason)));
  }, []);

  async function createReviewer(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (password !== confirmPassword) {
      setError("Passwords do not match.");
      return;
    }
    setSaving(true);
    setError("");
    try {
      const { data: reviewer } = await api.post<Reviewer>("/reviewers", {
        university_id: universityId,
        college_id: collegeId || null,
        full_name: name.trim(),
        email: email.trim(),
        password,
      });
      setOneTimePassword({
        reviewerId: reviewer.id,
        fullName: reviewer.full_name,
        username: reviewer.username,
        password,
      });
      setNotice("Reviewer account created.");
      setFormOpen(false);
      setName("");
      setEmail("");
      setPassword("");
      setConfirmPassword("");
      setCollegeId("");
      await Promise.all([loadReviewers(), loadUniversities()]);
    } catch (reason) {
      setError(getErrorMessage(reason));
    } finally {
      setSaving(false);
    }
  }

  async function resetPassword(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!resettingReviewer) return;
    if (resetPasswordValue !== confirmResetPassword) {
      setError("Passwords do not match.");
      return;
    }
    setSaving(true);
    setError("");
    setNotice("");
    try {
      const { data: reviewer } = await api.post<Reviewer>(
        `/reviewers/${resettingReviewer.id}/reset-password`,
        { password: resetPasswordValue },
      );
      setOneTimePassword({
        reviewerId: reviewer.id,
        fullName: reviewer.full_name,
        username: reviewer.username,
        password: resetPasswordValue,
      });
      setNotice(`Password reset for ${reviewer.full_name}. Their active sessions were revoked.`);
      setResettingReviewer(null);
      setResetPasswordValue("");
      setConfirmResetPassword("");
      await loadReviewers();
    } catch (reason) {
      setError(getErrorMessage(reason));
    } finally {
      setSaving(false);
    }
  }

  async function toggleReviewer(reviewer: Reviewer) {
    const nextActive = !reviewer.is_active;
    if (!window.confirm(`${nextActive ? "Activate" : "Deactivate"} ${reviewer.full_name}?`)) return;
    setError("");
    setNotice("");
    try {
      await api.patch(`/reviewers/${reviewer.id}`, { is_active: nextActive });
      setNotice(`Reviewer ${nextActive ? "activated" : "deactivated"}.`);
      await loadReviewers();
    } catch (reason) {
      setError(getErrorMessage(reason));
    }
  }

  async function deleteReviewer(reviewer: Reviewer) {
    if (!window.confirm(
      `Permanently delete reviewer account for ${reviewer.full_name}? Accounts with assignments or review history cannot be deleted.`
    )) return;
    setDeletingReviewerId(reviewer.id);
    setError("");
    setNotice("");
    try {
      await api.delete(`/reviewers/${reviewer.id}`);
      setReviewers((current) => current.filter((item) => item.id !== reviewer.id));
      setColleges((current) => current.map((college) => college.reviewer_id === reviewer.id
        ? { ...college, reviewer_id: null, reviewer_name: null, reviewer_email: null }
        : college));
      setNotice(`Reviewer account for ${reviewer.full_name} was permanently deleted.`);
    } catch (reason) {
      setError(getErrorMessage(reason));
    } finally {
      setDeletingReviewerId(null);
    }
  }

  function startEdit(reviewer: Reviewer) {
    setFormOpen(false);
    setResettingReviewer(null);
    setEditingReviewer(reviewer);
    setEditName(reviewer.full_name);
    setEditEmail(reviewer.email);
    setError("");
  }

  async function saveReviewer(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!editingReviewer) return;
    setSaving(true);
    setError("");
    try {
      await api.patch(`/reviewers/${editingReviewer.id}`, {
        full_name: editName.trim(),
        email: editEmail.trim(),
      });
      setNotice("Reviewer details updated.");
      setEditingReviewer(null);
      await loadReviewers();
    } catch (reason) {
      setError(getErrorMessage(reason));
    } finally {
      setSaving(false);
    }
  }

  function clearSearch() {
    setSearchText("");
    setSearch("");
  }

  const availableUniversities = universities.filter((item) => item.status === "active");
  const availableColleges = colleges.filter((item) => item.university_id === universityId && !item.reviewer_id);

  return <PortalLayout role="admin">
    <div className="flex flex-col justify-between gap-5 sm:flex-row sm:items-end">
      <div><p className="text-sm font-medium text-navy">ADMIN WORKSPACE</p><h1 className="mt-2 text-[30px] font-bold tracking-tight text-ink">Reviewer management</h1><p className="mt-2 text-sm text-slate-500">Provision a university-wide reviewer or a reviewer scoped to one active college.</p></div>
      <button onClick={() => { setError(""); setFormOpen(!formOpen); setEditingReviewer(null); setResettingReviewer(null); }} disabled={!availableUniversities.length} className="inline-flex items-center justify-center gap-2 rounded-xl bg-navy px-4 py-2.5 text-sm font-semibold text-white hover:bg-[#102f5e] disabled:cursor-not-allowed disabled:opacity-50"><UserPlus size={17} />Create reviewer</button>
    </div>

    {notice && <div role="status" className="mt-6 flex items-start justify-between gap-3 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-800"><span className="flex items-start gap-2"><Check className="mt-0.5 shrink-0" size={16} />{notice}</span><button aria-label="Dismiss" onClick={() => setNotice("")}><X size={15} /></button></div>}
    {oneTimePassword && <section aria-labelledby="reviewer-password-title" className="mt-4 rounded-xl border border-amber-300 bg-amber-50 px-4 py-4 text-amber-950">
      <div className="flex items-start justify-between gap-4">
        <div className="min-w-0">
          <h2 id="reviewer-password-title" className="text-sm font-bold">New password for {oneTimePassword.fullName}</h2>
          <p className="mt-1 text-xs">Username: {oneTimePassword.username}. Copy this password now; it cannot be viewed again after you dismiss this message or leave this page.</p>
          <code className="mt-3 block select-all break-all rounded-lg border border-amber-200 bg-white px-3 py-2 font-mono text-base font-semibold tracking-wide">{oneTimePassword.password}</code>
        </div>
        <button type="button" aria-label="Dismiss and clear password" onClick={() => setOneTimePassword(null)} className="shrink-0 rounded-lg p-2 text-amber-800 hover:bg-amber-100"><X size={16} /></button>
      </div>
    </section>}
    {error && !formOpen && !resettingReviewer && <div role="alert" className="mt-6 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700">{error}</div>}

    {editingReviewer && <section className="mt-6 rounded-2xl border border-blue-100 bg-white p-5 shadow-card sm:p-6">
      <div className="flex items-start justify-between"><div><h2 className="text-base font-bold text-ink">Edit reviewer account</h2><p className="mt-1 text-sm text-slate-500">{editingReviewer.university_name} · Username: {editingReviewer.username}</p></div><button onClick={() => setEditingReviewer(null)} aria-label="Close form" className="rounded-lg p-2 text-slate-400 hover:bg-slate-50"><X size={18} /></button></div>
      <form onSubmit={saveReviewer} className="mt-5 grid gap-4 sm:grid-cols-2">
        <label className="text-sm font-medium text-slate-700">Full name<input className="form-input mt-2" required minLength={2} maxLength={160} value={editName} onChange={(event) => setEditName(event.target.value)} /></label>
        <label className="text-sm font-medium text-slate-700">Email address<input className="form-input mt-2" type="email" required value={editEmail} onChange={(event) => setEditEmail(event.target.value)} /></label>
        {error && <p role="alert" className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2.5 text-sm text-rose-700 sm:col-span-2">{error}</p>}
        <div className="flex justify-end gap-3 sm:col-span-2"><button type="button" onClick={() => setEditingReviewer(null)} className="rounded-xl border border-slate-200 px-4 py-2.5 text-sm font-semibold text-slate-600 hover:bg-slate-50">Cancel</button><button disabled={saving} className="rounded-xl bg-navy px-4 py-2.5 text-sm font-semibold text-white disabled:opacity-60">{saving ? "Saving…" : "Save changes"}</button></div>
      </form>
    </section>}

    {resettingReviewer && <section className="mt-6 rounded-2xl border border-blue-100 bg-white p-5 shadow-card sm:p-6">
      <div className="flex items-start justify-between"><div><h2 className="text-base font-bold text-ink">Reset reviewer password</h2><p className="mt-1 text-sm text-slate-500">Set a new password for {resettingReviewer.full_name}. Their active sessions will be revoked, and the new password will be shown once after saving.</p></div><button type="button" onClick={() => { setResettingReviewer(null); setResetPasswordValue(""); setConfirmResetPassword(""); setError(""); }} aria-label="Close reset form" className="rounded-lg p-2 text-slate-400 hover:bg-slate-50"><X size={18} /></button></div>
      <form onSubmit={resetPassword} className="mt-5 grid gap-4 sm:grid-cols-2">
        <PasswordField label="New password" value={resetPasswordValue} onChange={setResetPasswordValue} />
        <PasswordField label="Confirm new password" value={confirmResetPassword} onChange={setConfirmResetPassword} />
        {error && <p role="alert" className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2.5 text-sm text-rose-700 sm:col-span-2">{error}</p>}
        <div className="flex justify-end gap-3 sm:col-span-2"><button type="button" onClick={() => { setResettingReviewer(null); setResetPasswordValue(""); setConfirmResetPassword(""); setError(""); }} className="rounded-xl border border-slate-200 px-4 py-2.5 text-sm font-semibold text-slate-600 hover:bg-slate-50">Cancel</button><button disabled={saving} className="rounded-xl bg-navy px-4 py-2.5 text-sm font-semibold text-white disabled:opacity-60">{saving ? "Resetting…" : "Reset password"}</button></div>
      </form>
    </section>}

    {formOpen && <section className="mt-7 rounded-2xl border border-blue-100 bg-white p-5 shadow-card sm:p-6">
      <div className="flex items-start justify-between"><div><h2 className="text-base font-bold text-ink">Create reviewer account</h2><p className="mt-1 text-sm text-slate-500">Set a password with at least 12 characters. It will be shown once after account creation.</p></div><button onClick={() => setFormOpen(false)} aria-label="Close form" className="rounded-lg p-2 text-slate-400 hover:bg-slate-50"><X size={18} /></button></div>
      <form onSubmit={createReviewer} className="mt-5 grid gap-4 sm:grid-cols-2">
        <label className="text-sm font-medium text-slate-700">Full name<input className="form-input mt-2" required minLength={2} maxLength={160} value={name} onChange={(event) => setName(event.target.value)} /></label>
        <label className="text-sm font-medium text-slate-700">Email address<input className="form-input mt-2" type="email" required value={email} onChange={(event) => setEmail(event.target.value)} /></label>
        <PasswordField label="Password" value={password} onChange={setPassword} />
        <PasswordField label="Confirm password" value={confirmPassword} onChange={setConfirmPassword} />
        <label className="text-sm font-medium text-slate-700">Assigned university<select className="form-input mt-2" required value={universityId} onChange={(event) => { setUniversityId(event.target.value); setCollegeId(""); }}><option value="" disabled>Select an active university</option>{availableUniversities.map((university) => <option key={university.id} value={university.id}>{university.name} ({university.code})</option>)}</select></label>
        <label className="text-sm font-medium text-slate-700">College scope (optional)<select className="form-input mt-2" value={collegeId} onChange={(event) => setCollegeId(event.target.value)}><option value="">University-wide reviewer</option>{availableColleges.map((college) => <option key={college.id} value={college.id}>{college.name} ({college.code})</option>)}</select></label>
        {error && <p role="alert" className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2.5 text-sm text-rose-700 sm:col-span-2">{error}</p>}
        <div className="flex justify-end gap-3 sm:col-span-2"><button type="button" onClick={() => setFormOpen(false)} className="rounded-xl border border-slate-200 px-4 py-2.5 text-sm font-semibold text-slate-600 hover:bg-slate-50">Cancel</button><button disabled={saving || !universityId} className="rounded-xl bg-navy px-4 py-2.5 text-sm font-semibold text-white disabled:opacity-60">{saving ? "Creating…" : "Create account"}</button></div>
      </form>
    </section>}

    <div className="mt-7 grid gap-4 sm:grid-cols-2">
      <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-card"><div className="flex items-center justify-between"><div><p className="text-sm font-medium text-slate-500">Reviewer accounts</p><p className="mt-2 text-3xl font-bold text-ink">{reviewers.length}</p></div><div className="grid h-11 w-11 place-items-center rounded-xl bg-teal-50 text-teal-700"><UsersRound size={20} /></div></div><p className="mt-3 text-xs text-slate-500">One assigned account per university.</p></div>
      <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-card"><div className="flex items-center justify-between"><div><p className="text-sm font-medium text-slate-500">Active colleges without reviewers</p><p className="mt-2 text-3xl font-bold text-ink">{colleges.filter((item) => item.status === "active" && !item.reviewer_id).length}</p></div><div className="grid h-11 w-11 place-items-center rounded-xl bg-blue-50 text-navy"><ShieldCheck size={20} /></div></div><p className="mt-3 text-xs text-slate-500">College-scoped reviewer slots available.</p></div>
    </div>

    <section className="mt-7 overflow-hidden rounded-2xl border border-slate-200/80 bg-white shadow-card">
      <div className="flex flex-col justify-between gap-4 border-b border-slate-100 px-5 py-5 sm:flex-row sm:items-center sm:px-6"><div><h2 className="text-base font-bold text-ink">Reviewer accounts</h2><p className="mt-1 text-sm text-slate-500">A newly created or reset password appears here once. Existing passwords can’t be recovered.</p></div><div className="relative w-full sm:w-72"><Search aria-hidden="true" className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" size={16} /><input aria-label="Search reviewer accounts" className="form-input search-input search-input-clear h-10 w-full" value={searchText} onChange={(event) => setSearchText(event.target.value)} placeholder="Reviewer, university, or college" />{searchText && <button type="button" aria-label="Clear search" onClick={clearSearch} className="absolute right-2 top-1/2 -translate-y-1/2 rounded-md p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"><X size={15} /></button>}</div></div>
      <div className="overflow-x-auto"><table className="w-full min-w-[820px] text-left text-sm">
        <thead className="bg-slate-50/80 text-[11px] font-semibold uppercase tracking-wide text-slate-500"><tr><th className="px-6 py-3">Reviewer</th><th className="px-6 py-3">University / College</th><th className="px-6 py-3">Account status</th><th className="px-6 py-3">Password</th><th className="px-6 py-3 text-right">Actions</th></tr></thead>
        <tbody className="divide-y divide-slate-100">
          {loading && <tr><td colSpan={5} className="px-6 py-12 text-center text-sm text-slate-500">Loading reviewer accounts…</td></tr>}
          {!loading && reviewers.length === 0 && <tr><td colSpan={5} className="px-6 py-14 text-center"><div className="mx-auto grid h-11 w-11 place-items-center rounded-xl bg-slate-50 text-slate-400"><UsersRound size={20} /></div><p className="mt-3 text-sm font-semibold text-slate-700">No reviewer accounts found</p><p className="mt-1 text-xs text-slate-500">{search ? "Try a different search or clear the filter." : "Add a university first, then provision its reviewer account."}</p></td></tr>}
          {!loading && reviewers.map((reviewer) => <tr key={reviewer.id} className="hover:bg-slate-50/60">
            <td className="px-6 py-4"><p className="font-semibold text-slate-800">{reviewer.full_name}</p><p className="mt-1 text-xs text-slate-500">{reviewer.email}</p><p className="mt-1 text-[11px] font-medium text-navy">Login username: {reviewer.username}</p></td>
            <td className="px-6 py-4"><p className="font-medium text-slate-700">{reviewer.university_name}</p><p className="mt-1 text-xs text-slate-500">{reviewer.college_name ? `College: ${reviewer.college_name}` : `University-wide · ${reviewer.university_code}`}</p></td>
            <td className="px-6 py-4"><span className={`rounded-full px-2.5 py-1 text-[11px] font-semibold ${reviewer.is_active ? "bg-emerald-50 text-emerald-700" : "bg-amber-50 text-amber-800"}`}>{reviewer.is_active ? "Active" : "Inactive · approval needed"}</span></td>
            <td className="px-6 py-4">{oneTimePassword?.reviewerId === reviewer.id
              ? <code className="select-all break-all rounded bg-amber-50 px-2 py-1 font-mono text-xs font-semibold text-amber-950">{oneTimePassword.password}</code>
              : <span className="text-xs text-slate-500">Reset to set a new password</span>}</td>
            <td className="px-6 py-4"><div className="flex justify-end gap-2"><button onClick={() => startEdit(reviewer)} className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 px-2.5 py-2 text-xs font-semibold text-slate-600 hover:bg-slate-50"><Edit3 size={14} />Edit</button><button onClick={() => { setFormOpen(false); setEditingReviewer(null); setResettingReviewer(reviewer); setResetPasswordValue(""); setConfirmResetPassword(""); setError(""); setNotice(""); }} className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 px-2.5 py-2 text-xs font-semibold text-slate-600 hover:bg-slate-50"><KeyRound size={14} />Reset password</button><button onClick={() => void toggleReviewer(reviewer)} className={`rounded-lg px-2.5 py-2 text-xs font-semibold ${reviewer.is_active ? "border border-rose-100 text-rose-600 hover:bg-rose-50" : "border border-emerald-100 text-emerald-700 hover:bg-emerald-50"}`}>{reviewer.is_active ? "Deactivate" : "Activate"}</button><button onClick={() => void deleteReviewer(reviewer)} disabled={deletingReviewerId === reviewer.id} aria-label={`Delete reviewer ${reviewer.full_name}`} title="Delete reviewer" className="inline-flex items-center gap-1 rounded-lg border border-rose-100 px-2.5 py-2 text-xs font-semibold text-rose-600 hover:bg-rose-50 disabled:opacity-50"><Trash2 size={14} />Delete</button></div></td>
          </tr>)}
        </tbody>
      </table></div>
      <div className="border-t border-slate-100 px-5 py-3 text-xs text-slate-500 sm:px-6">Showing {reviewers.length} reviewer account{reviewers.length === 1 ? "" : "s"}{reviewers.length === 100 ? " (first 100)" : ""}</div>
    </section>
  </PortalLayout>;
}
