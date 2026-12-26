import { createFileRoute, Link } from "@tanstack/react-router";
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Briefcase, Search, ArrowUpRight, Loader2 } from "lucide-react";
import { DashboardLayout } from "@/components/dashboard/DashboardLayout";
import { Button } from "@/components/ui/button";

import { cn } from "@/lib/utils";
import { listCases, type BackendCase } from "@/lib/api";

export const Route = createFileRoute("/dashboard/cases/")({
  component: CasesListPage,
});

/** Map a backend risk_band string to the frontend's RiskLevel union */
function toRiskLevel(band: string): "LOW" | "MEDIUM" | "HIGH" | "CRITICAL" {
  const upper = band.toUpperCase();
  if (upper === "CRITICAL") return "CRITICAL";
  if (upper === "HIGH") return "HIGH";
  if (upper === "MEDIUM") return "MEDIUM";
  return "LOW";
}

/** Map backend recommended_action to the frontend display label */
function toRecommendation(action: string): "ALLOW" | "VERIFY" | "ESCALATE" {
  const upper = action.toUpperCase();
  if (upper.includes("ESCALAT") || upper.includes("BLOCK")) return "ESCALATE";
  if (upper.includes("FLAG") || upper.includes("MONITOR") || upper.includes("REVIEW")) return "VERIFY";
  return "ALLOW";
}

/** Convert a BackendCase to the shape the UI expects */
function backendCaseToUI(bc: BackendCase) {
  const riskLevel = toRiskLevel(bc.risk_band);
  return {
    id: bc.case_id,
    title: bc.transaction_id,
    alert: bc.recommended_action,
    openedAt: bc.opened_at,
    risk: { score: bc.risk_score, level: riskLevel, value: bc.risk_score != null ? Math.round(bc.risk_score * 10) / 10 : null, max: 100 },
    recommendation: toRecommendation(bc.recommended_action),
    status: bc.status,
  };
}

function CasesListPage() {
  const [searchTerm, setSearchTerm] = useState("");
  const [selectedFilter, setSelectedFilter] = useState<string>("ALL");

  const [offset, setOffset] = useState(0);
  const limit = 25;
  const {
    data: apiResponse,
    isLoading,
    isError,
    refetch,
  } = useQuery({
    queryKey: ["cases", selectedFilter, searchTerm.trim(), offset],
    queryFn: () =>
      listCases({
        risk_band: selectedFilter === "ALL" ? undefined : selectedFilter,
        limit, offset, search: searchTerm.trim(),
      }),
    retry: 1,
    staleTime: 0,
    refetchOnMount: "always",
  });

  const filteredCases = apiResponse?.cases.map(backendCaseToUI) ?? [];

  return (
    <DashboardLayout title="Cases Directory">
      <div className="space-y-6">
        {/* Top Header Controls */}
        <div className="flex flex-col sm:flex-row items-start sm:items-center justify-between gap-4 rounded-2xl border border-border bg-card p-6">
          <div className="flex items-center gap-3">
            <div className="flex size-10 items-center justify-center rounded-xl bg-violet/10 text-violet">
              <Briefcase className="size-5" />
            </div>
            <div>
              <h2 className="text-lg font-semibold text-foreground">Case directory</h2>
              <p className="text-xs text-muted-foreground">
                {apiResponse
                  ? `${apiResponse.total} matching cases`
                  : isLoading
                    ? "Loading cases…"
                    : "Case list unavailable"}
              </p>
            </div>
          </div>

          <div className="flex items-center gap-3 w-full sm:w-auto flex-wrap">
            {/* Search */}
            <div className="relative flex-1 sm:w-64">
              <input
                type="text"
                placeholder="Search case, transfer or action"
                value={searchTerm}
                maxLength={160}
                aria-label="Search cases"
                onChange={e => { setSearchTerm(e.target.value); setOffset(0); }}
                className="w-full rounded-xl border border-border bg-background pl-9 pr-4 py-2 text-xs text-foreground outline-none focus:ring-2 focus:ring-violet/20"
              />
              <Search className="absolute left-3 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
            </div>

            {/* Filter buttons */}
            <div className="flex items-center gap-1 rounded-xl border border-border bg-background p-1 text-xs">
              {["ALL", "CRITICAL", "HIGH", "MEDIUM", "LOW"].map((level) => (
                <button
                  key={level}
                  onClick={() => { setSelectedFilter(level); setOffset(0); }}
                  className={cn(
                    "rounded-lg px-2.5 py-1 font-medium transition-colors",
                    selectedFilter === level
                      ? "bg-violet text-white"
                      : "text-muted-foreground hover:text-foreground",
                  )}
                >
                  {level}
                </button>
              ))}
            </div>
          </div>
        </div>

        {/* Loading indicator */}
        {isLoading && (
          <div className="flex items-center justify-center gap-2 py-8 text-muted-foreground">
            <Loader2 className="size-4 animate-spin" />
            <span className="text-sm">Loading cases…</span>
          </div>
        )}

        {/* Case Table */}
        <div className="rounded-2xl border border-border bg-card overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-border bg-muted/30 text-xs font-semibold uppercase tracking-wider text-muted-foreground">
                  <th className="px-6 py-4 text-left">Case ID</th>
                  <th className="px-6 py-4 text-left">Status</th>
                  <th className="px-6 py-4 text-left">Risk Level</th>
                  <th className="px-6 py-4 text-left">Alert / Action</th>
                  <th className="px-6 py-4 text-left">AI Recommendation</th>
                  <th className="px-6 py-4 text-left">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {filteredCases.map((caseItem) => (
                  <tr key={caseItem.id} className="hover:bg-muted/20 transition-colors">
                    <td className="px-6 py-4">
                      <div>
                        <Link
                          to="/dashboard/cases/$caseId"
                          params={{ caseId: caseItem.id }}
                          className="font-semibold text-violet hover:underline flex items-center gap-1"
                        >
                          {caseItem.id}
                        </Link>
                        <p className="text-xs text-muted-foreground mt-0.5">{caseItem.title}</p>
                      </div>
                    </td>
                    <td className="px-6 py-4">
                      <span className="inline-flex items-center text-xs font-medium px-2 py-0.5 rounded-full bg-muted text-foreground">
                        {(caseItem as { status?: string }).status ?? "OPEN"}
                      </span>
                    </td>
                    <td className="px-6 py-4">
                      <div className="flex items-center gap-2">
                        <span
                          className={cn(
                            "font-bold text-xs px-2 py-0.5 rounded-full border",
                            caseItem.risk.level === "HIGH" || caseItem.risk.level === "CRITICAL"
                              ? "bg-risk-high/10 text-risk-high border-risk-high/20"
                              : caseItem.risk.level === "MEDIUM"
                                ? "bg-risk-medium/10 text-risk-medium border-risk-medium/20"
                                : "bg-risk-low/10 text-risk-low border-risk-low/20",
                          )}
                        >
                          {caseItem.risk.level}
                        </span>
                        <span className="text-xs text-muted-foreground">{caseItem.risk.value == null ? "Unscored" : `${caseItem.risk.value}/100`}</span>
                      </div>
                    </td>
                    <td className="px-6 py-4">
                      <span className="text-xs text-foreground">{caseItem.alert}</span>
                    </td>
                    <td className="px-6 py-4">
                      <span className="inline-flex items-center gap-1 text-xs font-semibold px-2.5 py-1 rounded-full bg-violet/10 text-violet">
                        {caseItem.recommendation}
                      </span>
                    </td>
                    <td className="px-6 py-4">
                      <Button asChild size="sm" variant="outline" className="text-xs gap-1">
                        <Link to="/dashboard/cases/$caseId" params={{ caseId: caseItem.id }}>
                          View Workspace
                          <ArrowUpRight className="size-3" />
                        </Link>
                      </Button>
                    </td>
                  </tr>
                ))}
                {filteredCases.length === 0 && !isLoading && !isError && (
                  <tr>
                    <td colSpan={6} className="px-6 py-12 text-center text-muted-foreground">
                      No cases found{searchTerm ? ` matching "${searchTerm}"` : ""}.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>

        {isError && (
          <div role="alert" className="flex items-center justify-center gap-2 text-sm">
            Cases unavailable. <Button variant="outline" onClick={() => refetch()}>Retry</Button>
          </div>
        )}
        {apiResponse && (offset > 0 || apiResponse.total > limit) && (
          <nav aria-label="Case pages" className="flex items-center justify-end gap-3 text-sm">
            <Button variant="outline" size="sm" disabled={offset === 0} onClick={() => setOffset(offset - limit)}>Previous</Button>
            <span>Page {1 + offset / limit}</span>
            <Button variant="outline" size="sm" disabled={offset + limit >= apiResponse.total} onClick={() => setOffset(offset + limit)}>Next</Button>
          </nav>
        )}
      </div>
    </DashboardLayout>
  );
}
