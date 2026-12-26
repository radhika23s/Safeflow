import { createFileRoute, redirect } from "@tanstack/react-router";

export const Route = createFileRoute("/dashboard/investigation")({
  beforeLoad: () => { throw redirect({ to: "/dashboard/cases", replace: true }); },
});
