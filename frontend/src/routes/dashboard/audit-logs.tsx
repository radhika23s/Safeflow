import { createFileRoute, redirect } from "@tanstack/react-router";

export const Route = createFileRoute("/dashboard/audit-logs")({
  beforeLoad: () => { throw redirect({ to: "/dashboard/audit", replace: true }); },
});
