import { useState } from "react";
import { FileDown } from "lucide-react";
import { apiRequest } from "@/lib/api";
import { Button } from "@/components/ui/button";

export function CasePDF({ id }: { id: string }) {
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);

  async function download() {
    setBusy(true);
    setFailed(false);
    try {
      const res = await apiRequest(
        "/api/reports/" + encodeURIComponent(id) + "/pdf",
      );
      if (res.headers.get("content-type") !== "application/pdf")
        throw new Error();
      const link = document.createElement("a");
      link.href = URL.createObjectURL(await res.blob());
      link.download = "SafeFlow-" + id + ".pdf";
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 30000);
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Button size="sm" variant="outline" disabled={busy} onClick={download}>
      <FileDown className="size-4" />
      {failed ? "Retry PDF" : busy ? "Preparing…" : "Download PDF"}
    </Button>
  );
}
