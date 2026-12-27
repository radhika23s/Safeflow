import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import {
  ArrowRight,
  CheckCircle2,
  FileSpreadsheet,
  FileUp,
  KeyRound,
  Loader2,
  LockKeyhole,
  Trash2,
} from "lucide-react";
import { DashboardLayout } from "@/components/dashboard/DashboardLayout";
import { Button } from "@/components/ui/button";
import { useRole } from "@/context/RoleContext";
import { apiFetch, useWorkspace, switchWorkspace } from "@/lib/api";

export const Route = createFileRoute("/dashboard/import")({
  component: FileReview,
});

type Kind = "payments" | "activity";
type Mapping = Record<string, string>;
type Files = Partial<Record<Kind, File>>;
interface Sheet {
  columns: string[];
  mapping: Mapping;
  count: number;
  required: string[];
  preview: string[][];
}
interface Preview {
  files: Partial<Record<Kind, Sheet>>;
  issues: { file: Kind; row: number; issue: string }[];
  issue_count: number;
}
interface Summary {
  expires: number;
  owner: boolean;
  flagged: number;
  employee_flags: number;
  review_cutoff: number;
  transfer_cutoff: number;
  activity_count: number;
  unmatched_events: number;
  rows: {
    ref: string;
    sender: string;
    recipient: string;
    timestamp: string;
    type: string;
    channel: string;
    case_id: string | null;
    amount: number;
    score: number;
    priority: number;
    signals: string[];
    staff: boolean;
  }[];
}
const kinds: Kind[] = ["payments", "activity"];
const titles = { payments: "Payments", activity: "Employee activity" };
const labels: Mapping = {
  transaction_id: "Transaction ID",
  sender: "From account",
  recipient: "To account",
  amount: "Amount in INR",
  timestamp: "Date and time",
  employee_id: "Employee ID",
  assigned: "Assigned (yes / no)",
  processed_by: "Processed by",
  type: "Payment type",
  currency: "Currency",
  channel: "Channel",
  account: "Account ID",
  action: "Employee action",
};
const panel = "rounded-2xl border border-border bg-card p-5 sm:p-6 space-y-4";
const input =
  "w-full min-w-0 rounded-lg border border-border bg-background px-3 py-2.5 text-sm";
const primary = "bg-violet text-white hover:bg-violet/90";
const example = (kind: Kind) => "/examples/" + kind + ".csv";

function message(e: unknown) {
  const text = e instanceof Error ? e.message : "";
  try {
    const detail = JSON.parse(text.replace(/^API [0-9]+: /, "")).detail;
    if (typeof detail === "string") return detail;
  } catch {
    /* Network failure */
  }
  return text.startsWith("Session expired")
    ? text
    : "Could not complete this request. Check the connection and retry.";
}

function FileReview() {
  const { role } = useRole();
  return (
    <DashboardLayout title="File review">
      {useWorkspace() ? (
        <Results />
      ) : role === "manager" ? (
        <Join />
      ) : role === "investigator" ? (
        <Upload />
      ) : (
        <p>Sign in as an investigator to review payment files.</p>
      )}
    </DashboardLayout>
  );
}

function Join() {
  const [code, setCode] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function join() {
    setBusy(true);
    try {
      const data = await apiFetch<{ workspace: string }>("/api/imports/join", {
        method: "POST",
        body: JSON.stringify({ code }),
      });
      switchWorkspace(data.workspace);
    } catch (e) {
      setError(message(e));
      setBusy(false);
    }
  }
  return (
    <section className={panel + " max-w-xl mx-auto"}>
      <KeyRound className="size-6 text-violet" />
      <h1 className="text-xl font-semibold">Join a file review</h1>
      <p className="text-sm text-muted-foreground">
        Enter the single-use code from the investigator. This grants access to
        all payments in that import.
      </p>
      <input
        className={input}
        aria-label="Review code"
        autoComplete="off"
        value={code}
        onChange={(e) => setCode(e.target.value)}
        placeholder="Review code"
      />
      {error && <p role="alert">{error}</p>}
      <Button
        className={primary}
        disabled={!code.trim() || busy}
        onClick={join}
      >
        Join review
      </Button>
    </section>
  );
}

function Upload() {
  const [files, setFiles] = useState<Files>({});
  const [preview, setPreview] = useState<Preview>();
  const [mapping, setMapping] = useState<Partial<Record<Kind, Mapping>>>({});
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");

  function select(next: Files) {
    setFiles(next);
    setPreview(undefined);
    setMapping({});
    setError("");
    setDirty(false);
  }

  async function submit(source: Files, analyse: boolean, columns = mapping) {
    setError("");
    setBusy(analyse ? "Scoring payments…" : "Checking columns…");
    try {
      const body = new FormData();
      for (const kind of kinds) {
        const file = source[kind];
        if (file) {
          if (file.size > 2097152) {
            setError("Each file must be 2 MB or smaller.");
            setBusy("");
            return;
          }
          body.append(kind, file);
        }
      }
      body.append("mapping", JSON.stringify(columns));
      if (analyse) {
        const result = await apiFetch<{ workspace: string }>(
          "/api/imports/analyse",
          { method: "POST", body },
        );
        switchWorkspace(result.workspace);
      } else {
        const result = await apiFetch<Preview>("/api/imports/preview", {
          method: "POST",
          body,
        });
        setPreview(result);
        setMapping(
          Object.fromEntries(
            Object.entries(result.files).map(([k, v]) => [k, v.mapping]),
          ),
        );
        setDirty(false);
        setBusy("");
      }
    } catch (e) {
      setError(message(e));
      setBusy("");
    }
  }

  async function samples() {
    setBusy("Loading examples…");
    try {
      const entries = await Promise.all(
        kinds.map(async (kind) => {
          const res = await fetch(example(kind));
          if (!res.ok) throw new Error();
          return [
            kind,
            new File([await res.blob()], kind + ".csv", { type: "text/csv" }),
          ] as const;
        }),
      );
      const sample = Object.fromEntries(entries);
      select(sample);
      await submit(sample, false, {});
    } catch {
      setError("Could not load the samples. Choose local files instead.");
      setBusy("");
    }
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Import payments</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Find payments to review and check what happened before a transfer.
          </p>
        </div>
        <Button variant="outline" disabled={!!busy} onClick={samples}>
          <FileSpreadsheet className="size-4" />
          Try sample files
        </Button>
      </div>
      <section className={panel}>
        <div className="grid gap-4 md:grid-cols-2">
          {kinds.map((kind) => (
            <div key={kind} className="min-w-0 space-y-2.5">
              <div className="flex items-center justify-between gap-2">
                <span className="font-semibold text-sm">
                  {titles[kind]}
                  {kind === "activity" && (
                    <span className="font-normal text-muted-foreground">
                      {" "}
                      · Optional
                    </span>
                  )}
                </span>
                <a
                  className="text-violet text-xs font-semibold hover:underline"
                  href={example(kind)}
                  download
                >
                  CSV template
                </a>
              </div>
              <label className="group flex min-h-32 cursor-pointer flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-violet/40 bg-violet/5 px-3 py-4 text-center hover:bg-violet/10 focus-within:ring-2 focus-within:ring-violet">
                {files[kind] ? (
                  <CheckCircle2 className="size-6 text-teal" />
                ) : (
                  <FileUp className="size-6 text-violet" />
                )}
                <span className="max-w-full truncate text-sm font-semibold">
                  {files[kind]?.name ?? "Choose a file"}
                </span>
                <span className="text-xs text-muted-foreground">
                  {files[kind]
                    ? "Click to replace"
                    : "CSV or XLSX · 2 MB · 1,000 rows"}
                </span>
                <input
                  type="file"
                  accept=".csv,.xlsx"
                  aria-label={titles[kind]}
                  className="sr-only"
                  disabled={!!busy}
                  onChange={(e) => {
                    const file = e.target.files?.[0];
                    if (file) select({ ...files, [kind]: file });
                    e.target.value = "";
                  }}
                />
              </label>
              <div className="text-xs leading-5 text-muted-foreground">
                {kind === "payments"
                  ? "Reference, sender, recipient, INR amount and time. Use YYYY-MM-DD HH:MM. Default time zone is IST. Missing types default to TRANSFER."
                  : "Staff ID, account, action, time and assignment. Use VIEW, CHANGE_PHONE, CHANGE_EMAIL, CHANGE_LIMIT or ADD_BENEFICIARY."}
              </div>
              {files[kind] && (
                <button
                  type="button"
                  className="text-xs font-medium underline"
                  disabled={!!busy}
                  onClick={() => {
                    const next = { ...files };
                    delete next[kind];
                    select(next);
                  }}
                >
                  Remove {titles[kind].toLowerCase()}
                </button>
              )}
            </div>
          ))}
        </div>
        <p className="flex items-start gap-2 rounded-lg bg-muted/60 p-3 text-xs leading-5 text-muted-foreground">
          <LockKeyhole className="mt-0.5 size-4 shrink-0" />
          Use anonymised IDs only. Files go to the API for validation. Imported
          data stays separate from other cases for up to two hours or until the
          server restarts. Reports use local processing.
        </p>
        {!preview && (
          <Button
            className={primary}
            disabled={!files.payments || !!busy}
            onClick={() => submit(files, false)}
          >
            Check files <ArrowRight className="size-4" />
          </Button>
        )}
      </section>
      {preview &&
        kinds.map((kind) => {
          const sheet = preview.files[kind];
          if (!sheet) return null;
          return (
            <section key={kind} className={panel}>
              <h2 className="text-base font-semibold">
                {titles[kind]}{" "}
                <span className="font-normal text-muted-foreground">
                  · {sheet.count} rows
                </span>
              </h2>
              <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
                {Object.keys(sheet.mapping).map((field) => (
                  <label
                    className="min-w-0 space-y-1 text-xs font-medium capitalize"
                    key={field}
                  >
                    <span>
                      {labels[field] || field}
                      {sheet.required.includes(field) && " *"}
                    </span>
                    <select
                      className={input}
                      disabled={!!busy}
                      value={mapping[kind]?.[field] || ""}
                      onChange={(e) => {
                        setMapping({
                          ...mapping,
                          [kind]: { ...mapping[kind], [field]: e.target.value },
                        });
                        setDirty(true);
                      }}
                    >
                      <option value="">
                        {sheet.required.includes(field)
                          ? "Select column"
                          : "Ignore"}
                      </option>
                      {sheet.columns.map((c) => (
                        <option key={c}>{c}</option>
                      ))}
                    </select>
                  </label>
                ))}
              </div>
              <div className="overflow-auto rounded-xl border border-border">
                <table className="w-full whitespace-nowrap text-left text-xs">
                  <thead className="bg-muted/60">
                    <tr>
                      {sheet.columns.map((c) => (
                        <th className="p-3" key={c}>
                          {c}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {sheet.preview.map((row, i) => (
                      <tr key={i} className="border-t border-border">
                        {row.map((cell, j) => (
                          <td key={j} className="p-3">
                            {cell || "—"}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          );
        })}
      {preview && (
        <div className={panel}>
          {!dirty && preview.issue_count > 0 && (
            <div role="alert" className="text-sm space-y-1">
              <strong>
                Check {preview.issue_count} issue(s) before analysis
              </strong>
              {preview.issues.map((e, i) => (
                <p key={i}>
                  {titles[e.file]} · Row {e.row} · {e.issue}
                </p>
              ))}
              {preview.issue_count > 12 && <p>Showing the first 12 issues.</p>}
            </div>
          )}
          <div className="flex items-center justify-between gap-4 flex-wrap">
            <p className="text-sm">
              {dirty
                ? "Recheck the updated columns."
                : preview.issue_count
                  ? "Correct the columns or replace the file."
                  : "All rows validated. Ready for review."}
            </p>
            {dirty || preview.issue_count ? (
              <Button
                className={primary}
                disabled={!!busy}
                onClick={() => submit(files, false)}
              >
                Recheck files
              </Button>
            ) : (
              <Button
                className={primary}
                disabled={!!busy}
                onClick={() => submit(files, true)}
              >
                Analyse payments <ArrowRight className="size-4" />
              </Button>
            )}
          </div>
        </div>
      )}
      {busy && (
        <p role="status" className="flex items-center gap-2 text-sm">
          <Loader2 className="size-4 animate-spin" />
          {busy}
        </p>
      )}
      {error && (
        <div
          role="alert"
          className="rounded-lg border border-risk-high/40 p-4 text-sm"
        >
          {error}
        </div>
      )}
    </div>
  );
}

function Results() {
  const navigate = useNavigate();
  const [opening, setOpening] = useState("");
  const [wide, setWide] = useState(false);
  const { data, isError, refetch } = useQuery({
    queryKey: ["file-review"],
    queryFn: () => apiFetch<Summary>("/api/imports/current"),
    retry: false,
  });
  const [code, setCode] = useState("");
  const [error, setError] = useState("");
  const [filter, setFilter] = useState("All payments");
  const [query, setQuery] = useState("");
  const [limit, setLimit] = useState(30);
  const [confirm, setConfirm] = useState(false);
  if (isError)
    return (
      <div className={panel} role="alert">
        Review unavailable. The session may have expired.{" "}
        <Button variant="outline" onClick={() => refetch()}>
          Retry
        </Button>{" "}
        <Button onClick={() => switchWorkspace(null)}>Exit review</Button>
      </div>
    );
  if (!data) return <p role="status">Loading payments…</p>;
  async function investigate(ref: string) {
    setOpening(ref);
    setError("");
    try {
      const result = await apiFetch<{ case_id: string }>(
        "/api/investigate/" + encodeURIComponent(ref),
        { method: "POST" },
      );
      await refetch();
      await navigate({
        to: "/dashboard/cases/$caseId",
        params: { caseId: result.case_id },
      });
    } catch (e) {
      setError(message(e));
    } finally {
      setOpening("");
    }
  }
  async function manage(remove: boolean) {
    setError("");
    try {
      if (remove) {
        await apiFetch("/api/imports/current", { method: "DELETE" });
        switchWorkspace(null);
      } else {
        const result = await apiFetch<{ code: string }>("/api/imports/invite", {
          method: "POST",
        });
        setCode(result.code);
      }
    } catch (e) {
      setError(message(e));
    }
  }
  const search = query.trim().toLowerCase();
  const pending = (row: Summary["rows"][number]) =>
    !row.case_id &&
    (row.signals.includes("Model review") ||
      (wide && row.signals.includes("Wider review")));
  const rows = data.rows.filter(
    (row) =>
      [row.ref, row.sender, row.recipient, row.case_id].some((value) =>
        value?.toLowerCase().includes(search),
      ) &&
      (filter === "Employee flags"
        ? row.staff
        : filter === "Model review"
          ? pending(row)
          : filter === "Cases"
            ? row.case_id
            : true),
  );
  return (
    <div className="space-y-5">
      <header className="flex flex-wrap justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold">Payment review</h1>
          <p className="text-sm text-muted-foreground mt-1">
            Expires {new Date(data.expires * 1000).toLocaleString()} · Export
            reports before leaving.
          </p>
        </div>
        {data.owner ? (
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" onClick={() => manage(false)}>
              <KeyRound className="size-4" />
              Invite manager
            </Button>
            <Button variant="outline" onClick={() => setConfirm(true)}>
              <Trash2 className="size-4" />
              Delete import
            </Button>
          </div>
        ) : (
          <Button asChild className={primary}>
            <Link to="/dashboard/approvals">Review requests</Link>
          </Button>
        )}
      </header>
      {code && (
        <section className={panel}>
          <h2 className="font-semibold">Single-use manager code</h2>
          <p className="text-sm">
            Valid for up to 10 minutes. A manager can open File review in
            another session and enter this code to see the entire import.
          </p>
          <input
            className={input + " font-mono"}
            readOnly
            aria-label="Manager code"
            onFocus={(e) => e.target.select()}
            value={code}
          />
        </section>
      )}
      {confirm && (
        <section className={panel}>
          <p>
            Delete these payments, cases and notes for everyone in this review?
          </p>
          <div className="flex gap-3">
            <Button variant="destructive" onClick={() => manage(true)}>
              Delete permanently
            </Button>
            <Button variant="outline" onClick={() => setConfirm(false)}>
              Cancel
            </Button>
          </div>
        </section>
      )}
      {error && <p role="alert">{error}</p>}
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        {Object.entries({
          Payments: data.rows.length,
          "Cases opened": data.flagged,
          "Staff events": data.activity_count,
          "Employee flags": data.employee_flags,
        }).map(([name, value]) => (
          <div
            className="rounded-xl border border-border bg-card p-4"
            key={name}
          >
            <p className="text-xs font-medium text-muted-foreground">{name}</p>
            <p className="mt-1 text-2xl font-semibold tabular-nums">{value}</p>
          </div>
        ))}
      </div>
      <p className="text-sm text-muted-foreground leading-6">
        Cases open at a model score of 50/100 or when a payment, network or
        staff rule triggers. Model review prioritises additional transfers from{" "}
        {data.transfer_cutoff}/100 and other payments from {data.review_cutoff}
        /100.
      </p>
      {data.unmatched_events > 0 && (
        <p role="status">
          {data.unmatched_events} staff event(s) have no matching payment
          account.
        </p>
      )}
      <div className={panel}>
        <div className="flex flex-wrap gap-2 items-center justify-between">
          <div className="flex gap-2 flex-wrap">
            {["All payments", "Cases", "Model review", "Employee flags"].map(
              (f) => (
                <Button
                  key={f}
                  size="sm"
                  variant={filter === f ? "default" : "outline"}
                  aria-pressed={filter === f}
                  onClick={() => {
                    setFilter(f);
                    setLimit(30);
                  }}
                >
                  {f}
                  {f === "Model review"
                    ? " · " + data.rows.filter(pending).length
                    : ""}
                </Button>
              ),
            )}
          </div>
          <input
            className={input + " sm:max-w-56"}
            type="search"
            aria-label="Search by reference, case or account"
            placeholder="Reference, case or account"
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setLimit(30);
            }}
          />
        </div>
        {filter === "Model review" && (
          <div className="rounded-lg border border-border bg-muted/40 p-3 text-sm">
            <label className="flex items-center gap-2 font-medium">
              <input
                type="checkbox"
                checked={wide}
                onChange={(e) => {
                  setWide(e.target.checked);
                  setLimit(30);
                }}
              />
              Include transfers from {data.review_cutoff} to below{" "}
              {data.transfer_cutoff}/100
            </label>
            <p className="mt-1 text-xs text-muted-foreground">
              Wider review catches more suspicious transfers and can flag many
              ordinary payments. Payments with a case already appear under
              Cases.
            </p>
          </div>
        )}
        <div className="overflow-auto">
          <table className="w-full text-left text-sm">
            <thead className="text-xs text-muted-foreground bg-muted/60">
              <tr>
                {[
                  "Reference · IST",
                  "From → To",
                  "Amount",
                  "Model",
                  "Priority",
                  "Signals at import",
                  "Case",
                ].map((col) => (
                  <th className="p-3 whitespace-nowrap" key={col}>
                    {col}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.slice(0, limit).map((row) => (
                <tr
                  key={row.ref}
                  className="border-b border-border last:border-b-0"
                >
                  <td className="p-3 text-xs">
                    <span className="font-mono">{row.ref}</span>
                    <time
                      dateTime={row.timestamp}
                      className="block text-muted-foreground whitespace-nowrap mt-1"
                    >
                      {new Date(row.timestamp).toLocaleString("en-IN", {
                        timeZone: "Asia/Kolkata",
                        dateStyle: "medium",
                        timeStyle: "short",
                      })}
                    </time>
                  </td>
                  <td className="p-3 text-xs">
                    <div className="font-mono break-all">
                      {row.sender} → {row.recipient}
                    </div>
                    <div className="mt-1 text-muted-foreground">
                      {row.type} · {row.channel}
                    </div>
                  </td>
                  <td className="p-3 tabular-nums">
                    ₹{row.amount.toLocaleString("en-IN")}
                  </td>
                  <td className="p-3">{row.score}/100</td>
                  <td className="p-3 font-semibold">{row.priority}/100</td>
                  <td className="p-3 min-w-40 text-xs">
                    {row.signals.join(" · ") || "No flags"}
                  </td>
                  <td className="p-3">
                    {row.case_id ? (
                      <Link
                        className="font-semibold text-foreground underline underline-offset-4 whitespace-nowrap"
                        to="/dashboard/cases/$caseId"
                        params={{ caseId: row.case_id }}
                      >
                        Open case →
                      </Link>
                    ) : data.owner ? (
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={!!opening}
                        aria-label={"Investigate " + row.ref}
                        onClick={() => investigate(row.ref)}
                      >
                        {opening === row.ref ? "Opening…" : "Investigate"}
                      </Button>
                    ) : (
                      "—"
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {!rows.length && (
          <p className="text-sm text-muted-foreground">
            No payments match this filter.
          </p>
        )}
        {rows.length > limit && (
          <Button variant="outline" onClick={() => setLimit(limit + 30)}>
            Show more
          </Button>
        )}
      </div>
    </div>
  );
}
