"use client";

import React, { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  ExternalLink,
  FileText,
  RefreshCw,
  Trash2,
  UploadCloud,
} from "lucide-react";
import { API_BASE, api } from "@/lib/api";
import type { AssignmentProject } from "@/lib/types";
import { formatBytes } from "@/lib/utils";
import { Badge, Button, Card, Field, Textarea } from "@/components/ui/primitives";

export function SourceStep({
  project,
  runAction,
}: {
  project: AssignmentProject;
  runAction: (label: string, fn: () => Promise<any>, nextStep?: string) => Promise<any>;
}) {
  const [text, setText] = useState(project.extracted_text);
  const fileRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    setText(project.extracted_text);
  }, [project.extracted_text]);

  const handleAddFiles = async (fl: FileList | null) => {
    if (!fl || !fl.length) return;
    await runAction("Uploading & extracting files", async () => {
      for (const file of Array.from(fl)) {
        const fd = new FormData();
        fd.append("file", file);
        await api(`/api/projects/${project.id}/upload`, { method: "POST", body: fd });
      }
      await api(`/api/projects/${project.id}/extract`, { method: "POST" });
    });
    if (fileRef.current) fileRef.current.value = "";
  };

  const hasIssues = project.files.some((f) => f.extraction_status !== "ok");

  return (
    <div className="grid gap-6 lg:grid-cols-12">
      {/* Left column: Uploaded source files & extraction status */}
      <div className="lg:col-span-5 space-y-4">
        <Card className="p-5 space-y-4">
          <div className="flex items-center justify-between">
            <div>
              <h2 className="text-sm font-semibold text-ink">Source Files</h2>
              <p className="mt-0.5 text-xs text-ink-muted">
                PDF, DOCX, PNG, or JPG uploaded to this project.
              </p>
            </div>
            <input
              ref={fileRef}
              type="file"
              multiple
              accept=".pdf,.docx,.png,.jpg,.jpeg"
              onChange={(e) => handleAddFiles(e.target.files)}
              className="sr-only"
            />
            <Button variant="secondary" size="sm" onClick={() => fileRef.current?.click()}>
              <UploadCloud className="h-3.5 w-3.5" />
              Add File
            </Button>
          </div>

          {project.files.length === 0 ? (
            <div className="rounded-lg border border-dashed border-stone-300 bg-stone-50/70 p-5 text-center text-xs text-ink-muted">
              No files uploaded yet. Add a PDF, DOCX, or image, or type/paste instructions directly on the right.
            </div>
          ) : (
            <div className="space-y-2.5">
              {project.files.map((f) => {
                const tone =
                  f.extraction_status === "ok"
                    ? "success"
                    : f.extraction_status === "partial" || f.extraction_status === "empty"
                    ? "warn"
                    : f.extraction_status === "failed"
                    ? "danger"
                    : "neutral";
                return (
                  <div
                    key={f.id}
                    className="rounded-lg border border-line bg-white p-3 space-y-2"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="flex items-start gap-2.5 min-w-0">
                        <FileText className="mt-0.5 h-4 w-4 shrink-0 text-ink-subtle" />
                        <div className="min-w-0">
                          <p className="truncate text-xs font-semibold text-ink">
                            {f.original_filename}
                          </p>
                          <p className="mt-0.5 text-[11px] font-mono text-ink-subtle tabular-nums">
                            {f.file_type.toUpperCase()} · {formatBytes(f.file_size)}
                            {f.page_count > 0 ? ` · ${f.page_count} pg` : ""}
                          </p>
                        </div>
                      </div>
                      <Badge tone={tone}>{f.extraction_status}</Badge>
                    </div>

                    {f.extraction_note && (
                      <p className="rounded-md bg-amber-50 px-2.5 py-1.5 text-[11px] text-amber-900">
                        {f.extraction_note}
                      </p>
                    )}

                    <div className="flex items-center justify-between pt-1 border-t border-stone-100">
                      <a
                        href={`${API_BASE}/api/projects/${project.id}/files/${f.id}/preview`}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1 text-[11px] font-medium text-accent hover:underline"
                      >
                        <ExternalLink className="h-3 w-3" />
                        Preview original
                      </a>
                      <button
                        type="button"
                        onClick={() =>
                          runAction("Removing file", () =>
                            api(`/api/projects/${project.id}/files/${f.id}`, { method: "DELETE" })
                          )
                        }
                        className="inline-flex items-center gap-1 text-[11px] text-red-600 hover:text-red-700"
                      >
                        <Trash2 className="h-3 w-3" />
                        Remove
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          )}

          {project.files.length > 0 && (
            <Button
              variant="secondary"
              size="sm"
              className="w-full"
              onClick={() =>
                runAction("Re-extracting text", () =>
                  api(`/api/projects/${project.id}/extract`, { method: "POST" })
                )
              }
            >
              <RefreshCw className="h-3.5 w-3.5" />
              Re-run Text Extraction &amp; OCR
            </Button>
          )}
        </Card>

        {hasIssues ? (
          <div className="flex items-start gap-2.5 rounded-xl border border-amber-200 bg-amber-50 p-4 text-xs text-amber-900">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" />
            <div>
              <p className="font-semibold">Review extracted text carefully</p>
              <p className="mt-1 leading-relaxed">
                One or more pages had OCR or extraction warnings. Correct any missing questions or typos on the right before running assignment analysis.
              </p>
            </div>
          </div>
        ) : (
          project.files.length > 0 && (
            <div className="flex items-start gap-2.5 rounded-xl border border-emerald-200 bg-emerald-50 p-4 text-xs text-emerald-900">
              <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" />
              <div>
                <p className="font-semibold">Extraction complete</p>
                <p className="mt-1">
                  All uploaded files were extracted cleanly. You can still edit the source text before analysis.
                </p>
              </div>
            </div>
          )
        )}
      </div>

      {/* Right column: Editable extracted text */}
      <div className="lg:col-span-7">
        <Card className="p-5 space-y-4">
          <div className="flex items-center justify-between">
            <div>
              <h2 className="text-sm font-semibold text-ink">Extracted Assignment Text</h2>
              <p className="mt-0.5 text-xs text-ink-muted">
                Verify question numbers, word limits, and rubric instructions. Edits here are used by the Assignment Analyzer.
              </p>
            </div>
            <span className="font-mono text-xs text-ink-subtle tabular-nums">
              {text.trim() ? text.trim().split(/\s+/).length : 0} words
            </span>
          </div>

          <Field label="Source instructions / content" htmlFor="source-text-editor">
            <Textarea
              id="source-text-editor"
              rows={18}
              value={text}
              onChange={(e) => setText(e.target.value)}
              placeholder="Extracted text appears here, or paste your assignment prompt / draft directly…"
              className="font-mono text-xs leading-relaxed"
            />
          </Field>

          <div className="flex flex-wrap items-center justify-end gap-2 pt-1">
            <Button
              variant="secondary"
              onClick={() =>
                runAction("Saving source text", () =>
                  api(`/api/projects/${project.id}/text`, { method: "PUT", json: { text } })
                )
              }
            >
              Save Text Only
            </Button>
            <Button
              disabled={!text.trim()}
              onClick={() =>
                runAction(
                  "Analyzing assignment instructions",
                  async () => {
                    await api(`/api/projects/${project.id}/text`, { method: "PUT", json: { text } });
                    await api(`/api/projects/${project.id}/analyze`, { method: "POST" });
                  },
                  "analysis"
                )
              }
            >
              Save &amp; Analyze Assignment
              <ArrowRight className="h-4 w-4" />
            </Button>
          </div>
        </Card>
      </div>
    </div>
  );
}
