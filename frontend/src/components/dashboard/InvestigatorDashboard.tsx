import { Link } from "@tanstack/react-router";
import { useQuery } from "@tanstack/react-query";
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  FileUp,
  TrendingUp,
  Zap,
} from "lucide-react";
import { StatCard } from "./StatCard";
import { InsiderSummaryWidget } from "./InsiderSummaryWidget";

import { cn } from "@/lib/utils";
import type { Case } from "@/types/investigation";
import { useWorkspace, getCaseStats, listCases, getAuditLog } from "@/lib/api";

const getStatusBadge = (recommendation: string) => {
  switch (recommendation) {
    case "ESCALATE":
      return "bg-risk-high/10 text-risk-high border-risk-high/20";
    case "VERIFY":
      return "bg-risk-medium/10 text-risk-medium border-risk-medium/20";
    case "ALLOW":
      return "bg-risk-low/10 text-risk-low border-risk-low/20";
    default:
      return "bg-muted text-muted-foreground border-border";
  }
};

const getRiskColor = (level: string) => {
  switch (level) {
    case "HIGH":
      return "text-risk-high";
    case "CRITICAL":
      return "text-risk-critical";
    case "MEDIUM":
      return "text-risk-medium";
    case "LOW":
      return "text-risk-low";
    default:
      return "text-muted-foreground";
  }
};

export interface InvestigatorDashboardProps {
  userRole?: string;
}

export function InvestigatorDashboard({ userRole = "investigator" }: InvestigatorDashboardProps) {


  // Try to fetch real stats from backend
  const { data: stats } = useQuery({
    queryKey: ["caseStats"],
    queryFn: getCaseStats,
    retry: 1,
    staleTime: 15_000,
  });

  // Fetch real cases from backend SQLite
  const { data: casesData } = useQuery({
    queryKey: ["recentCases"],
    queryFn: () => listCases({ limit: 6 }),
    staleTime: 15_000,
  });

  // Fetch real audit entries from backend SQLite
  const { data: auditData } = useQuery({
    queryKey: ["recentAudit"],
    queryFn: () => getAuditLog(),
    staleTime: 15_000,
  });

  const displayCases: Case[] =
    casesData?.cases && casesData.cases.length > 0
      ? casesData.cases.map((c) => ({
          id: c.case_id,
          alert:
            c.transaction?.type
              ? `${c.transaction.type} transaction alert`
              : c.analyst_notes || "Automated telemetry alert",
          openedAt: c.opened_at,
          risk: {
            value: Math.round(c.risk_score),
            max: 100,
            level: (c.risk_band?.toUpperCase() as any) || "MEDIUM",
            factors: [],
          },
          recommendation: (c.recommended_action?.toUpperCase() as any) || "VERIFY",
          evidence: [],
          transactionId: c.transaction_id,
        }))
      : [];

  const countByStatus = (status: string) =>
    stats ? stats.by_status.find(s => s.status === status)?.count ?? 0 : "—";
  const highRiskCases = stats
    ? stats.by_band.filter(b => ["HIGH", "CRITICAL"].includes(b.risk_band)).reduce((sum, b) => sum + b.count, 0)
    : "—";

  const riskDistribution = {
    HIGH: stats
      ? (stats.by_band.find((b) => b.risk_band === "HIGH")?.count ?? 0)
      : displayCases.filter((c) => c.risk.level === "HIGH").length,
    MEDIUM: stats
      ? (stats.by_band.find((b) => b.risk_band === "MEDIUM")?.count ?? 0)
      : displayCases.filter((c) => c.risk.level === "MEDIUM").length,
    LOW: stats
      ? (stats.by_band.find((b) => b.risk_band === "LOW")?.count ?? 0)
      : displayCases.filter((c) => c.risk.level === "LOW").length,
  };

  const activityEvents =
    auditData && auditData.length > 0
      ? auditData.slice(0, 5).map((entry, idx) => ({
          id: entry.id || `audit-${idx}`,
          type: entry.action.toLowerCase().includes("escalat")
            ? "escalate"
            : entry.action.toLowerCase().includes("decision") || entry.action.toLowerCase().includes("approv")
            ? "complete"
            : "alert",
          description: `${entry.action}: ${entry.details || `Case ${entry.case_id}`}`,
          time: entry.timestamp
            ? new Date(entry.timestamp).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
            : "Recently",
          icon: entry.action.toLowerCase().includes("escalat")
            ? AlertTriangle
            : entry.action.toLowerCase().includes("decision") || entry.action.toLowerCase().includes("approv")
            ? CheckCircle2
            : TrendingUp,
        }))
      : [];

  return (
    <div className="space-y-6">
      {!useWorkspace() && <Link to="/dashboard/import" className="flex items-center justify-between gap-4 rounded-xl border border-violet/25 bg-violet/5 px-5 py-4 hover:bg-violet/10">
        <span><strong className="block text-sm">Import payments</strong><span className="text-xs text-muted-foreground">Check a CSV or Excel file, or try six sample payments.</span></span>
        <FileUp className="size-5 shrink-0 text-violet" />
      </Link>}
      <section>
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <StatCard label="Open Cases" value={countByStatus("OPEN")} icon={<Zap className="size-4" />} />
          <StatCard
            label="High Risk Cases"
            value={highRiskCases}
            icon={<AlertTriangle className="size-4" />}

          />
          <StatCard label="Monitoring" value={countByStatus("MONITORING")} icon={<Clock className="size-4" />} />
          <StatCard label="Escalated Cases" value={countByStatus("ESCALATED")} icon={<TrendingUp className="size-4" />} />
        </div>
      </section>

      {/* Risk Overview */}
      <section>
        <h2 className="text-base font-bold tracking-tight text-foreground mb-3.5">Risk Distribution Overview</h2>
        <div className="grid gap-4 sm:grid-cols-3">
          {/* High Risk */}
          <div className="rounded-2xl border border-border bg-card p-5 shadow-xs transition-all hover:border-risk-high/30">
            <div className="flex items-start justify-between gap-3">
              <div>
                <p className="text-[11px] font-semibold tracking-wider text-muted-foreground uppercase">High Risk</p>
                <p className="mt-2 text-3xl font-bold text-risk-high">{riskDistribution.HIGH}</p>
                <p className="mt-1.5 text-xs text-muted-foreground">Cases requiring immediate triage</p>
              </div>
              <div className="flex size-10 items-center justify-center rounded-xl bg-risk-high/10 text-risk-high border border-risk-high/20">
                <AlertTriangle className="size-5" />
              </div>
            </div>
          </div>

          {/* Medium Risk */}
          <div className="rounded-2xl border border-border bg-card p-5 shadow-xs transition-all hover:border-risk-medium/30">
            <div className="flex items-start justify-between gap-3">
              <div>
                <p className="text-[11px] font-semibold tracking-wider text-muted-foreground uppercase">Medium Risk</p>
                <p className="mt-2 text-3xl font-bold text-risk-medium">{riskDistribution.MEDIUM}</p>
                <p className="mt-1.5 text-xs text-muted-foreground">Active monitoring & review</p>
              </div>
              <div className="flex size-10 items-center justify-center rounded-xl bg-risk-medium/10 text-risk-medium border border-risk-medium/20">
                <TrendingUp className="size-5" />
              </div>
            </div>
          </div>

          {/* Low Risk */}
          <div className="rounded-2xl border border-border bg-card p-5 shadow-xs transition-all hover:border-risk-low/30">
            <div className="flex items-start justify-between gap-3">
              <div>
                <p className="text-[11px] font-semibold tracking-wider text-muted-foreground uppercase">Low Risk</p>
                <p className="mt-2 text-3xl font-bold text-risk-low">{riskDistribution.LOW}</p>
                <p className="mt-1.5 text-xs text-muted-foreground">Standard compliance checks</p>
              </div>
              <div className="flex size-10 items-center justify-center rounded-xl bg-risk-low/10 text-risk-low border border-risk-low/20">
                <CheckCircle2 className="size-5" />
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* Insider Risk Summary */}
      <InsiderSummaryWidget />

      {/* Recent Investigations */}
      <section>
        <div className="flex items-center justify-between mb-3.5">
          <h2 className="text-base font-bold tracking-tight text-foreground">Recent Investigations</h2>
          <Link to="/dashboard/cases" className="text-xs font-semibold text-violet hover:underline">
            View All Cases →
          </Link>
        </div>
        <div className="rounded-2xl border border-border bg-card shadow-xs overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-border bg-muted/40 text-[11px] font-semibold uppercase tracking-wider text-muted-foreground font-mono">
                  <th className="px-5 py-3.5">Case Reference</th>
                  <th className="px-5 py-3.5">Risk Score</th>
                  <th className="px-5 py-3.5">Telemetry Alert</th>
                  <th className="px-5 py-3.5">AI Recommendation</th>
                  <th className="px-5 py-3.5">Opened</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {displayCases.map((caseItem) => (
                  <tr key={caseItem.id} className="hover:bg-muted/20 transition-colors">
                    <td className="px-5 py-3.5">
                      <Link
                        to="/dashboard/cases/$caseId"
                        params={{ caseId: caseItem.id }}
                        className="font-bold text-violet hover:underline text-xs"
                      >
                        {caseItem.id}
                      </Link>
                    </td>
                    <td className="px-5 py-3.5">
                      <div className="flex items-center gap-2">
                        <span className={cn("font-bold text-xs", getRiskColor(caseItem.risk.level))}>
                          {caseItem.risk.level}
                        </span>
                        <span className="text-[11px] text-muted-foreground">({caseItem.risk.value}/100)</span>
                      </div>
                    </td>
                    <td className="px-5 py-3.5">
                      <span className="text-muted-foreground text-xs">{caseItem.alert}</span>
                    </td>
                    <td className="px-5 py-3.5">
                      <span
                        className={cn(
                          "inline-flex items-center rounded-full px-2.5 py-0.5 text-[11px] font-semibold border",
                          getStatusBadge(caseItem.recommendation),
                        )}
                      >
                        {caseItem.recommendation}
                      </span>
                    </td>
                    <td className="px-5 py-3.5 text-muted-foreground text-[11px]">
                      {new Date(caseItem.openedAt).toLocaleDateString()}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </section>

      {/* Investigation Activity */}
      <section>
        <h2 className="text-base font-bold tracking-tight text-foreground mb-3.5">Investigation Audit Telemetry</h2>
        <div className="rounded-2xl border border-border bg-card p-5 sm:p-6 shadow-xs">
          <div className="space-y-4">
            {activityEvents.map((event, idx) => {
              const EventIcon = event.icon;
              return (
                <div
                  key={event.id}
                  className={cn(
                    "flex items-start gap-3.5 pb-3.5",
                    idx !== activityEvents.length - 1 && "border-b border-border",
                  )}
                >
                  <div
                    className={cn(
                      "flex size-8 items-center justify-center rounded-xl flex-shrink-0 border",
                      event.type === "escalate"
                        ? "bg-risk-high/10 text-risk-high border-risk-high/20"
                        : event.type === "alert"
                          ? "bg-risk-medium/10 text-risk-medium border-risk-medium/20"
                          : event.type === "complete"
                            ? "bg-risk-low/10 text-risk-low border-risk-low/20"
                            : "bg-violet/10 text-violet border-violet/20",
                    )}
                  >
                    <EventIcon className="size-4" />
                  </div>
                  <div className="flex-1 min-w-0">
                    <p className="text-xs font-medium text-foreground leading-relaxed">{event.description}</p>
                    <p className="mt-0.5 text-[11px] text-muted-foreground font-mono">{event.time}</p>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      </section>
    </div>
  );
}
