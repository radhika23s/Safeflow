import { createFileRoute, redirect } from "@tanstack/react-router";

export const Route = createFileRoute("/dashboard/escalations")({
  beforeLoad: () => { throw redirect({ to: "/dashboard/approvals", replace: true }); },
});
