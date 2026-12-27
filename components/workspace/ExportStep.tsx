"use client";

import React, { useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Download,
  FileDown,
  FileText,
  RefreshCw,
  XCircle,
} from "lucide-react";
import { API_BASE, api } from "@/lib/api";
import type { AssignmentProject } from "@/lib/types";
import { formatBytes, formatDate } from "@/lib/utils";
import { DocumentPreview } from "@/components/DocumentPreview";
import { Badge, Button, Card, CheckboxField } from "@/components/ui/primitives";

export function ExportStep({
  project,
  runAction,
  goToStep,
}: {
  project: AssignmentProject;
  runAction: (label: string, fn: () => Promise<any>, nextStep?: string) => Promise<any>;
  goToStep?: (step: string) => void;
}) {
  const [exportDocx, setExportDocx] = useState(true);
  const [exportPdf, setExportPdf] = useState(true);
  const [notes, setNotes] = useState<string[]>([]);

  const unanswered = project.sections
    .filter((s) => !(s.edited_text || s.generated_text).trim())
    .map((s) => s.question_number);
  const canExport = project.sections.length > 0 && unanswered.length === 0 && (exportDocx || exportPdf);
  const checks = project.quality_report?.checks || [];

  const handleExport = async () => {
    const formats: string[] = [];
    if (exportDocx) formats.push("docx");
    if (exportPdf) formats.push("pdf");
    const res = await runAction("Building DOCX & rendering PDF", () =>
      api<{ notes: string[] }>(`/api/projects/${project.id}/export`, {
        method: "POST",
        json: { formats },
      })
    );
    if (res?.notes) setNotes(res.notes);
  };

  return (
    <div className="grid gap-6 lg:grid-cols-12">
      {/* Left: Pre-flight Quality Checks, Export Controls & History */}
      <div className="lg:col-span-5 space-y-5">
        {/* Quality Pre-flight */}
        <Card className="p-5 space-y-3">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <h2 className="text-sm font-semibold text-ink">Pre-Export Quality Checks</h2>
              {typeof project.quality_report?.average_ai_score === "number" && (
                <Badge
                  tone={project.quality_report.average_ai_score >= 8.5 ? "success" : "warn"}
                >
                  AI Score {project.quality_report.average_ai_score.toFixed(1)}/10
                </Badge>
              )}
            </div>
            <button
              type="button"
              onClick={() =>
                runAction("Running quality check", () =>
                  api(`/api/projects/${project.id}/quality-check`, { method: "POST" })
                )
              }
              className="inline-flex items-center gap-1 text-xs font-medium text-accent hover:underline"
            >
              <RefreshCw className="h-3 w-3" />
              Re-run
            </button>
          </div>

          {checks.length === 0 ? (
            <p className="text-xs text-ink-muted">
              Click Re-run to check completeness, word counts, citations, and extraction flags.
            </p>
          ) : (
            <ul className="space-y-2">
              {checks.map((chk) => (
                <li
                  key={chk.id}
                  className="flex items-start gap-2.5 rounded-lg border border-line bg-stone-50/50 p-2.5 text-xs"
                >
                  {chk.status === "pass" ? (
                    <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" />
                  ) : chk.status === "warn" ? (
                    <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
                  ) : (
                    <XCircle className="mt-0.5 h-4 w-4 shrink-0 text-red-600" />
                  )}
                  <div>
                    <p className="font-semibold text-ink">{chk.label}</p>
                    <p className="mt-0.5 text-ink-muted">{chk.detail}</p>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </Card>

        {/* Export Controls */}
        <Card className="p-5 space-y-4">
          <div>
            <h2 className="text-sm font-semibold text-ink">Export Assignment</h2>
            <p className="mt-0.5 text-xs text-ink-muted">
              DOCX is generated as the editable primary document; PDF is rendered from it for consistent layout.
            </p>
          </div>

          <div className="space-y-2.5">
            <CheckboxField
              checked={exportDocx}
              onChange={setExportDocx}
              label="Editable Word Document (.docx)"
              description="Formatted headings, tables, cover page, page numbers, and hanging-indent references."
            />
            <CheckboxField
              checked={exportPdf}
              onChange={setExportPdf}
              label="Submission PDF (.pdf)"
              description="Rendered from the finalized DOCX for clean, print-ready submission."
            />
          </div>

          {checks.some((c) => c.id === "qa_audit" && c.status === "fail") && goToStep && (
            <div className="rounded-lg border border-red-200 bg-red-50 p-3 text-xs text-red-900 space-y-2">
              <p className="font-semibold">QA consistency issue detected before export</p>
              <p>Review the flagged table or calculation in the Editor and click Auto-Fix QA Issues for 10/10 accuracy.</p>
              <Button variant="secondary" size="sm" onClick={() => goToStep("editor")}>
                Return to Editor &amp; Fix
              </Button>
            </div>
          )}

          {unanswered.length > 0 && (
            <div className="rounded-lg border border-red-200 bg-red-50 p-3 text-xs text-red-800">
              Complete all unanswered sections before exporting: {unanswered.join(", ")}.
            </div>
          )}

          <Button size="lg" className="w-full" disabled={!canExport} onClick={handleExport}>
            <FileDown className="h-4 w-4" />
            Generate &amp; Save Export
          </Button>

          {notes.length > 0 && (
            <div className="rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-xs text-emerald-900 space-y-1">
              {notes.map((n, i) => (
                <p key={i}>{n}</p>
              ))}
            </div>
          )}
        </Card>

        {/* Export History */}
        <Card className="p-5 space-y-3">
          <h2 className="text-sm font-semibold text-ink">
            Export History{" "}
            <span className="ml-1 font-mono text-xs font-normal text-ink-subtle tabular-nums">
              ({project.exports.length})
            </span>
          </h2>
          {project.exports.length === 0 ? (
            <p className="text-xs text-ink-muted">No files exported for this assignment yet.</p>
          ) : (
            <div className="divide-y divide-line rounded-lg border border-line bg-white">
              {project.exports.map((exp) => (
                <div key={exp.id} className="flex items-center justify-between gap-2 px-3.5 py-2.5">
                  <div className="flex items-center gap-2.5 min-w-0">
                    <FileText className="h-4 w-4 shrink-0 text-ink-subtle" />
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <Badge tone={exp.format === "pdf" ? "danger" : "info"}>
                          {exp.format.toUpperCase()}
                        </Badge>
                        <span className="text-xs font-mono text-ink-subtle tabular-nums">
                          {formatBytes(exp.file_size)}
                        </span>
                      </div>
                      <p className="mt-0.5 text-[11px] text-ink-subtle truncate">
                        {formatDate(exp.created_at)}
                        {exp.renderer ? ` · ${exp.renderer}` : ""}
                      </p>
                    </div>
                  </div>
                  <a href={`${API_BASE}/api/exports/${exp.id}/download`}>
                    <Button variant="secondary" size="sm">
                      <Download className="h-3.5 w-3.5" />
                      Download
                    </Button>
                  </a>
                </div>
              ))}
            </div>
          )}
        </Card>
      </div>

      {/* Right: Final Full Document Preview (Section 5.6) */}
      <div className="lg:col-span-7 space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="text-xs font-semibold uppercase tracking-wide text-ink-muted">
            Final Document Preview
          </h2>
          <span className="font-mono text-xs text-ink-subtle tabular-nums">
            {project.sections.length} section{project.sections.length === 1 ? "" : "s"} ·{" "}
            {project.sections.reduce((a, s) => a + s.word_count, 0)} words
          </span>
        </div>
        <DocumentPreview
          project={project}
          settings={project.doc_settings || {}}
          sections={project.sections}
        />
      </div>
    </div>
  );
}
