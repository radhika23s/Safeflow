import { useState } from "react";
import { ArrowRight, CheckCircle2, Circle, Eye, LoaderCircle, ShieldAlert, ChevronRight, Activity } from "lucide-react";
import { agents as defaultAgents } from "@/data/mock-investigation";
import type { Agent } from "@/types/investigation";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";

export type InvestigationAgentState = "Waiting" | "Running" | "Completed" | "Needs Review";

export interface InvestigationAgentProgress {
  status: InvestigationAgentState;
  activity: string;
  progress?: number;
  findingCount?: number;
}

const pipelineAgentIds = ["score", "context", "reason", "decision", "validator"];

const defaultProgress: Record<string, InvestigationAgentProgress> = {};

const pipelineAgents = defaultAgents.filter((agent) => pipelineAgentIds.includes(agent.id));

const serviceNameMap: Record<string, string> = {
  score: "XGBoost Risk Engine",
  context: "Graph Topology Engine",
  reason: "Regulatory Reasoning",
  decision: "Decision Recommendation",
  validator: "Citation & Audit Validator",
};

export interface AgentStatusProps {
  agents?: Agent[];
  progressByAgent?: Record<string, InvestigationAgentProgress>;
  onViewInvestigation?: () => void;
  className?: string;
}

function StatusMark({ status }: { status: InvestigationAgentState }) {
  if (status === "Completed") return <CheckCircle2 className="size-3.5 text-teal" aria-hidden="true" />;
  if (status === "Running") return <LoaderCircle className="size-3.5 animate-spin text-violet" aria-hidden="true" />;
  if (status === "Needs Review") return <ShieldAlert className="size-3.5 text-risk-medium" aria-hidden="true" />;
  return <Circle className="size-3.5 text-muted-foreground" aria-hidden="true" />;
}

const statusBadgeStyle: Record<InvestigationAgentState, string> = {
  Completed: "bg-teal/10 text-teal border-teal/20",
  Running: "bg-violet/10 text-violet border-violet/20",
  Waiting: "bg-muted text-muted-foreground border-border",
  "Needs Review": "bg-risk-medium/10 text-risk-medium border-risk-medium/20",
};

export function AgentStatus({
  agents = pipelineAgents,
  progressByAgent = defaultProgress,
  onViewInvestigation,
  className,
}: AgentStatusProps) {
  const [selectedAgentId, setSelectedAgentId] = useState<string | null>(null);

  return (
    <section
      className={cn("rounded-xl border border-border bg-card p-5 sm:p-6 shadow-xs", className)}
      aria-labelledby="ai-investigation-title"
    >
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between border-b border-border/80 pb-4">
        <div>
          <p className="text-[10px] font-semibold tracking-[0.14em] text-muted-foreground uppercase font-mono">
            Investigation Services
          </p>
          <h2 id="ai-investigation-title" className="mt-0.5 text-base font-bold tracking-tight text-foreground">
            Case workflow support
          </h2>
        </div>
        {onViewInvestigation && <Button type="button" variant="outline" size="sm" onClick={onViewInvestigation} className="h-8 text-xs gap-1.5">
          <Eye className="size-3.5" aria-hidden="true" />
          Review case log
        </Button>}
      </div>

      <div className="mt-4 divide-y divide-border/70 rounded-lg border border-border/80 bg-background/50 overflow-hidden">
        {agents.map((agent, index) => {
          const details = progressByAgent[agent.id] ?? {
            status: "Waiting",
            activity: "Awaiting upstream input",
            progress: 0,
            findingCount: 0,
          };
          const serviceName = serviceNameMap[agent.id] || agent.name;
          const isExpanded = selectedAgentId === agent.id;

          return (
            <div key={agent.id} className="transition-colors hover:bg-muted/10">
              <button
                type="button"
                onClick={() => setSelectedAgentId(isExpanded ? null : agent.id)}
                className="flex w-full items-center justify-between gap-3 p-3.5 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet/20"
              >
                <div className="flex items-center gap-3 min-w-0 flex-1">
                  <span className="flex size-6 items-center justify-center rounded-md bg-muted font-mono text-[11px] font-bold text-muted-foreground flex-shrink-0">
                    {String(index + 1).padStart(2, "0")}
                  </span>
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2 flex-wrap">
                      <p className="text-xs font-bold text-foreground truncate">{serviceName}</p>
                    </div>
                    <p className="text-[11px] text-muted-foreground truncate mt-0.5">{details.activity}</p>
                  </div>
                </div>

                <div className="flex items-center gap-4 flex-shrink-0">
                  <span
                    className={cn(
                      "inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px] font-semibold",
                      statusBadgeStyle[details.status],
                    )}
                  >
                    <StatusMark status={details.status} />
                    {details.status}
                  </span>

                  <ChevronRight className={cn("size-4 text-muted-foreground transition-transform duration-200", isExpanded && "rotate-90")} />
                </div>
              </button>

              {isExpanded && (
                <div className="bg-muted/30 p-3.5 border-t border-border/60 text-xs space-y-2 font-sans">
                  <div className="flex items-center justify-between text-muted-foreground">
                    <span>Service scope</span>
                    <span className="font-medium text-foreground">{agent.role}</span>
                  </div>
                  <div className="flex items-center justify-between text-muted-foreground">
                    <span>Findings registered</span>
                    <span className="font-mono font-bold text-foreground">{details.findingCount == null ? "—" : details.findingCount}</span>
                  </div>
                  <div className="flex items-center justify-between text-muted-foreground">
                    <span>Execution layer</span>
                    <span className="font-mono uppercase text-[10px] text-violet font-semibold">{agent.tier} tier</span>
                  </div>
                </div>
              )}
            </div>
          );
        })}
      </div>
    </section>
  );
}
