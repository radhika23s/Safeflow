import { Link } from "@tanstack/react-router";
import { useQuery } from "@tanstack/react-query";
import { CheckCircle2, ClipboardList, Timer, ShieldAlert } from "lucide-react";
import { Button } from "@/components/ui/button";
import { getCaseStats, pendingReviews } from "@/lib/api";
import { StatCard } from "./StatCard";

export function ManagerDashboard({userRole}: {userRole: string}) {
  const {data, isPending, isError, refetch} = useQuery({
    queryKey: ["reviews"], queryFn: pendingReviews, enabled: userRole === "manager", refetchInterval: 15000,
  });
  const {data:stats} = useQuery({
    queryKey: ["caseStats"], queryFn: getCaseStats, enabled: userRole === "manager", refetchInterval: 15000,
  });
  if (userRole !== "manager") return <p>Manager access required.</p>;
  const queue = data?.cases ?? [];
  return (
    <div className="space-y-5">
      {stats && data && <div className="grid gap-4 sm:grid-cols-3">
        <StatCard label="Pending reviews" value={queue.length} icon={<Timer className="size-4" />} />
        <StatCard label="Critical in queue" value={queue.filter(c=>c.risk_band==="CRITICAL").length} icon={<ShieldAlert className="size-4"/>} />
        <StatCard label="Closed cases" value={stats.by_status.find(s=>s.status==="CLOSED")?.count ?? 0} icon={<CheckCircle2 className="size-4"/>}/>
      </div>}
      <section className="overflow-hidden rounded-2xl border border-border bg-card shadow-xs">
        <div className="flex items-center justify-between gap-3 p-5">
          <h2 className="flex items-center gap-2 text-lg font-semibold"><ClipboardList className="size-5 text-violet"/>Pending approvals</h2>
          <Button size="sm" variant="outline" onClick={()=>refetch()}>Refresh</Button>
        </div>
        {isError ? <p role="alert" className="px-5 pb-6">Could not load the queue. Try refreshing.</p>
         : isPending ? <p className="px-5 pb-6">Loading requests…</p>
         : queue.length===0 ? <p className="px-5 pb-6 text-muted-foreground">No cases awaiting review.</p>
         : queue.map(item=>(
           <article key={item.case_id} className="flex flex-wrap items-center justify-between gap-4 border-t border-border p-5">
             <div className="min-w-0 flex-1">
               <div className="flex flex-wrap items-center gap-3">
                 <strong className="break-all font-mono text-sm">{item.case_id}</strong>
                 <span className="rounded-md bg-muted px-2 py-1 text-xs font-medium">{item.risk_band} · {item.risk_score}/100</span>
               </div>
               <p className="mt-2 text-xs text-muted-foreground">{item.maker_name} · {new Date(item.requested_at+'Z').toLocaleString('en-IN')}</p>
               {item.notes && <p className="mt-2 break-words text-sm">{item.notes}</p>}
             </div>
             <Button asChild size="sm"><Link to="/dashboard/cases/$caseId" params={{caseId:item.case_id}}>Review case</Link></Button>
           </article>
         ))}
      </section>
      <Link to="/dashboard/cases" className="text-sm font-medium text-violet">All cases →</Link>
    </div>
  );
}
