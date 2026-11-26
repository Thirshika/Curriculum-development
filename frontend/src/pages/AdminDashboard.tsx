import { useEffect, useState } from "react";
import { Building2, CircleCheck, FileText, Plus, UsersRound } from "lucide-react";
import { Link } from "react-router-dom";
import api from "../api/client";
import PortalLayout from "../components/PortalLayout";
import StatCard from "../components/StatCard";
import { useAuth } from "../auth/AuthContext";
import type { AdminDashboardData } from "../types";

export default function AdminDashboard() {
  const { user } = useAuth();
  const [data, setData] = useState<AdminDashboardData | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    api.get<AdminDashboardData>("/admin/dashboard")
      .then(({ data: dashboard }) => setData(dashboard))
      .catch(() => setError("Dashboard data could not be loaded. Please refresh to try again."));
  }, []);

  return <PortalLayout role="admin">
    <div className="flex flex-col justify-between gap-5 sm:flex-row sm:items-end">
      <div><p className="text-sm font-medium text-navy">ADMIN WORKSPACE</p><h1 className="mt-2 text-[30px] font-bold tracking-tight text-ink">Good day, {user?.full_name.split(" ")[0]}</h1><p className="mt-2 text-sm text-slate-500">Your central overview of the curriculum review platform.</p></div>
      <Link to="/admin/universities" className="inline-flex items-center gap-2 rounded-xl bg-navy px-4 py-2.5 text-sm font-semibold text-white hover:bg-[#102f5e]"><Plus size={17} />Add university</Link>
    </div>
    {error && <div role="alert" className="mt-6 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700">{error}</div>}
    <div className="mt-8 grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
      <StatCard label="Universities" value={data?.total_universities ?? "—"} detail="Registered in the platform" icon={Building2} tone="blue" />
      <StatCard label="Reviewer accounts" value={data?.reviewer_accounts ?? "—"} detail="University reviewer logins" icon={UsersRound} tone="teal" />
      <StatCard label="Programmes" value={data?.total_programmes ?? "—"} detail="University-specific academic programmes" icon={FileText} tone="amber" />
      <StatCard label="Generated drafts" value={data?.total_curricula ?? "—"} detail="AI curriculum drafts ready for review" icon={CircleCheck} tone="green" />
    </div>
    {!data && !error && <p className="mt-5 text-xs text-slate-400">Loading platform metrics…</p>}
  </PortalLayout>;
}
