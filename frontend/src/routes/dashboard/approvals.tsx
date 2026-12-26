import { createFileRoute } from "@tanstack/react-router";
import { DashboardLayout } from "@/components/dashboard/DashboardLayout";
import { ManagerDashboard } from "@/components/dashboard/ManagerDashboard";
import { useRole } from "@/context/RoleContext";

export const Route = createFileRoute("/dashboard/approvals")({component: ApprovalsPage});

function ApprovalsPage() {
  const { role } = useRole();
  return <DashboardLayout title="Approvals"><ManagerDashboard userRole={role} /></DashboardLayout>;
}
