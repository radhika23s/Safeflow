import { CasePDF } from "@/components/investigation/CasePDF";
import { useState } from "react";
import { createFileRoute, Link } from "@tanstack/react-router";
import { useQuery } from "@tanstack/react-query";
import { FileText, Download, CheckCircle2, Eye, Loader2 } from "lucide-react";
import { DashboardLayout } from "@/components/dashboard/DashboardLayout";
import { Button } from "@/components/ui/button";
import { listCases } from "@/lib/api";

export const Route = createFileRoute("/dashboard/reports")({
  component: ReportsPage,
});

function ReportsPage() {
  const [offset, setOffset] = useState(0);
  const limit = 25;
  const { data: casesData, isLoading, isError } = useQuery({
    queryKey: ["cases", "reports", offset],
    queryFn: () => listCases({ limit, offset, has_report: true }),
    retry: 1,
    staleTime: 10_000,
  });

  const reports = (casesData?.cases ?? []).filter(c=>c.str_draft || c.investigation_report).map(c=>({
    id:`REP-${c.case_id}`, caseId:c.case_id,
    title:c.str_draft?"Suspicious transaction draft":"Investigation summary",
    status:"Generated", type:c.str_draft?"STR draft":"Internal review",
    date:new Date(c.updated_at || c.opened_at).toLocaleDateString("en-IN"),
    author:c.analyst_id || "SafeFlow", body:c.str_draft || c.investigation_report || "",
  }));

  const downloadReport = (reportItem: (typeof reports)[0]) => {
    const textContent = reportItem.body;
    const blob = new Blob([textContent], { type: "text/plain" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${reportItem.id}_${reportItem.caseId}.txt`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <DashboardLayout title="Reports & Regulatory Filings">
      <div className="space-y-6">
        <div className="flex flex-col sm:flex-row items-start sm:items-center justify-between gap-4 rounded-2xl border border-border bg-card p-6">
          <div className="flex items-center gap-3">
            <div className="flex size-10 items-center justify-center rounded-xl bg-violet/10 text-violet">
              <FileText className="size-5" />
            </div>
            <div>
              <h2 className="text-lg font-semibold text-foreground">Investigation reports</h2>
              <p className="text-xs text-muted-foreground">
                Open a case or export its latest draft for review.
              </p>
            </div>
          </div>
          <Button asChild size="sm" className="gap-2 bg-violet text-white">
            <Link to="/dashboard/cases">
              <FileText className="size-4" />
              View Active Cases
            </Link>
          </Button>
        </div>

        {isLoading && (
          <div className="flex items-center justify-center gap-2 py-8 text-muted-foreground">
            <Loader2 className="size-4 animate-spin" />
            <span className="text-sm">Loading reports…</span>
          </div>
        )}

        <div className="rounded-2xl border border-border bg-card overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-border bg-muted/30 text-xs font-semibold uppercase tracking-wider text-muted-foreground">
                  <th className="px-6 py-4 text-left">Report Title</th>
                  <th className="px-6 py-4 text-left">Case Reference</th>
                  <th className="px-6 py-4 text-left">Type</th>
                  <th className="px-6 py-4 text-left">Status</th>
                  <th className="px-6 py-4 text-left">Generated Date</th>
                  <th className="px-6 py-4 text-left">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {reports.map((report) => (
                  <tr key={report.id} className="hover:bg-muted/20 transition-colors">
                    <td className="px-6 py-4">
                      <div>
                        <p className="font-semibold text-foreground">{report.title}</p>
                        <p className="text-xs text-muted-foreground">
                          {report.id} · By {report.author}
                        </p>
                      </div>
                    </td>
                    <td className="px-6 py-4">
                      <Link
                        to="/dashboard/cases/$caseId"
                        params={{ caseId: report.caseId }}
                        className="font-semibold text-violet hover:underline text-xs"
                      >
                        {report.caseId}
                      </Link>
                    </td>
                    <td className="px-6 py-4">
                      <span className="text-xs text-muted-foreground">{report.type}</span>
                    </td>
                    <td className="px-6 py-4">
                      <span className="inline-flex items-center gap-1 text-xs font-semibold px-2.5 py-0.5 rounded-full bg-teal/10 text-teal border border-teal/20">
                        <CheckCircle2 className="size-3" />
                        {report.status}
                      </span>
                    </td>
                    <td className="px-6 py-4 text-xs text-muted-foreground">{report.date}</td>
                    <td className="px-6 py-4">
                      <div className="flex items-center gap-2">
                        <Button
                          asChild
                          size="sm"
                          variant="outline"
                          className="text-xs gap-1"
                        >
                          <Link to="/dashboard/cases/$caseId" params={{ caseId: report.caseId }}>
                            <Eye className="size-3" />
                            View
                          </Link>
                        </Button>
                        <CasePDF id={report.caseId} />
                        <Button
                          onClick={() => downloadReport(report)}
                          size="sm"
                          variant="outline"
                          className="text-xs gap-1"
                        >
                          <Download className="size-3" />
                          Export
                        </Button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        {casesData && (offset > 0 || casesData.total > limit) && (
          <nav aria-label="Report pages" className="flex items-center justify-end gap-3 text-sm">
            <Button variant="outline" size="sm" disabled={offset === 0} onClick={() => setOffset(offset - limit)}>Previous</Button>
            <span>Page {1 + offset / limit}</span>
            <Button variant="outline" size="sm" disabled={offset + limit >= casesData.total} onClick={() => setOffset(offset + limit)}>Next</Button>
          </nav>
        )}
        {!isError && !isLoading && !reports.length && (
          <p className="text-center text-sm text-muted-foreground">Run a case investigation to create a report.</p>
        )}
        {isError && (
          <p className="text-center text-xs text-muted-foreground">
            ⚠ Reports unavailable
          </p>
        )}
      </div>
    </DashboardLayout>
  );
}
