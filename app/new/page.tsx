"use client";

import React, { Suspense, useEffect, useMemo, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  FileImage,
  FileText,
  Loader2,
  UploadCloud,
  X,
} from "lucide-react";
import { api } from "@/lib/api";
import type { AssignmentProject } from "@/lib/types";
import { formatBytes, TEMPLATE_CARDS } from "@/lib/utils";
import { Badge, Button, Card, Field, Input, Select, Textarea } from "@/components/ui/primitives";

interface StagedFile {
  file: File;
  previewUrl?: string;
}

function NewAssignmentInner() {
  const router = useRouter();
  const params = useSearchParams();
  const initialTemplate = params.get("template") || "hec_standard";

  const [title, setTitle] = useState("");
  const [subject, setSubject] = useState("");
  const [template, setTemplate] = useState(initialTemplate);
  const [staged, setStaged] = useState<StagedFile[]>([]);
  const [manualText, setManualText] = useState("");
  const [dragActive, setDragActive] = useState(false);

  const [stageMsg, setStageMsg] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    return () => {
      staged.forEach((s) => {
        if (s.previewUrl) URL.revokeObjectURL(s.previewUrl);
      });
    };
  }, [staged]);

  const addFiles = (list: FileList | null) => {
    if (!list) return;
    setError("");
    const accepted: StagedFile[] = [];
    for (const file of Array.from(list)) {
      const ext = file.name.split(".").pop()?.toLowerCase() || "";
      if (!["pdf", "docx", "png", "jpg", "jpeg"].includes(ext)) {
        setError(`Unsupported file "${file.name}". Use PDF, DOCX, PNG, or JPG.`);
        continue;
      }
      if (file.size > 25 * 1024 * 1024) {
        setError(`"${file.name}" exceeds the 25 MB limit.`);
        continue;
      }
      const isImg = ["png", "jpg", "jpeg"].includes(ext);
      accepted.push({
        file,
        previewUrl: isImg ? URL.createObjectURL(file) : undefined,
      });
    }
    if (accepted.length) {
      setStaged((prev) => [...prev, ...accepted]);
    }
  };

  const removeFile = (idx: number) => {
    setStaged((prev) => {
      const target = prev[idx];
      if (target?.previewUrl) URL.revokeObjectURL(target.previewUrl);
      return prev.filter((_, i) => i !== idx);
    });
  };

  const totalSize = useMemo(
    () => staged.reduce((acc, s) => acc + s.file.size, 0),
    [staged]
  );

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!staged.length && !manualText.trim()) {
      setError("Upload at least one assignment file or paste assignment instructions below.");
      return;
    }

    setBusy(true);
    setError("");
    try {
      setStageMsg("Creating assignment project…");
      const proj = await api<AssignmentProject>("/api/projects", {
        json: {
          title: title.trim() || "Untitled assignment",
          subject: subject.trim(),
          template,
        },
      });

      for (let i = 0; i < staged.length; i += 1) {
        setStageMsg(`Uploading file ${i + 1} of ${staged.length} (${staged[i].file.name})…`);
        const fd = new FormData();
        fd.append("file", staged[i].file);
        await api(`/api/projects/${proj.id}/upload`, { method: "POST", body: fd });
      }

      if (staged.length) {
        setStageMsg("Extracting document text, headings, and tables (with OCR fallback)…");
        const extracted = await api<AssignmentProject>(`/api/projects/${proj.id}/extract`, {
          method: "POST",
        });

        if (manualText.trim()) {
          const merged = [extracted.extracted_text, manualText.trim()].filter(Boolean).join("\n\n");
          await api(`/api/projects/${proj.id}/text`, {
            method: "PUT",
            json: { text: merged },
          });
        }

        const hasWarnings = extracted.files.some((f) => f.extraction_status !== "ok");
        let isGemini = false;
        try {
          const st = await api<{ ai_provider: string }>("/api/settings");
          isGemini = st.ai_provider === "gemini";
        } catch {
          // ignore
        }

        // With Gemini active, run multimodal AI analysis even on scanned PDFs/images
        if (isGemini || (!hasWarnings && (extracted.extracted_text.trim() || manualText.trim()))) {
          setStageMsg(
            isGemini && hasWarnings
              ? "Reading document with Gemini Vision & analyzing assignment details…"
              : "Analyzing assignment instructions, course details, and questions with AI…"
          );
          await api(`/api/projects/${proj.id}/analyze`, { method: "POST" });
          router.push(`/projects/${proj.id}?step=analysis`);
          return;
        }
        // If offline extraction had warnings or failed pages, route to Source review step
        router.push(`/projects/${proj.id}?step=source`);
        return;
      }

      // Manual text only
      setStageMsg("Saving instructions and analyzing assignment brief…");
      await api(`/api/projects/${proj.id}/text`, {
        method: "PUT",
        json: { text: manualText.trim() },
      });
      await api(`/api/projects/${proj.id}/analyze`, { method: "POST" });
      router.push(`/projects/${proj.id}?step=analysis`);
    } catch (err: any) {
      setError(err.message);
      setBusy(false);
      setStageMsg("");
    }
  };

  return (
    <div className="mx-auto max-w-3xl px-6 py-8 lg:px-10">
      <header className="mb-6">
        <h1 className="text-2xl font-semibold tracking-tight text-ink">New Assignment</h1>
        <p className="mt-1 text-sm text-ink-muted">
          Upload an assignment brief or existing draft (PDF, DOCX, PNG, JPG). The workflow will extract text, identify questions, and let you review everything before generation.
        </p>
      </header>

      <form onSubmit={handleSubmit} className="space-y-6">
        <Card className="p-5 space-y-4">
          <div className="grid gap-4 sm:grid-cols-2">
            <Field
              label="Assignment title (optional)"
              htmlFor="new-title"
              hint="Leave blank to detect automatically from your document."
            >
              <Input
                id="new-title"
                name="title"
                placeholder="e.g. Computer Networks — Assignment 2"
                value={title}
                onChange={(e) => setTitle(e.target.value)}
              />
            </Field>
            <Field label="Course / subject (optional)" htmlFor="new-subject">
              <Input
                id="new-subject"
                name="subject"
                placeholder="e.g. CS-301 Computer Networks"
                value={subject}
                onChange={(e) => setSubject(e.target.value)}
              />
            </Field>
          </div>

          <Field label="Document template" htmlFor="new-template">
            <Select
              id="new-template"
              name="template"
              value={template}
              onChange={(e) => setTemplate(e.target.value)}
            >
              {TEMPLATE_CARDS.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.name} — {t.summary}
                </option>
              ))}
            </Select>
          </Field>
        </Card>

        {/* File Upload + Preview */}
        <Card className="p-5 space-y-4">
          <div>
            <h2 className="text-sm font-semibold text-ink">Upload Source Files</h2>
            <p className="mt-0.5 text-xs text-ink-muted">
              Supports digital PDFs, scanned PDFs (OCR), Word documents (.docx), and images (.png, .jpg) up to 25 MB each.
            </p>
          </div>

          <label
            onDragOver={(e) => {
              e.preventDefault();
              setDragActive(true);
            }}
            onDragLeave={() => setDragActive(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragActive(false);
              addFiles(e.dataTransfer.files);
            }}
            className={`flex cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed px-6 py-10 text-center transition-colors ${
              dragActive
                ? "border-accent bg-accent-soft/50"
                : "border-stone-300 bg-stone-50/60 hover:border-stone-400"
            }`}
          >
            <UploadCloud className="h-8 w-8 text-accent" />
            <span className="mt-2.5 text-sm font-medium text-ink">
              Drop assignment files here, or click to browse
            </span>
            <span className="mt-1 text-xs text-ink-subtle">PDF · DOCX · PNG · JPG/JPEG</span>
            <input
              type="file"
              multiple
              accept=".pdf,.docx,.png,.jpg,.jpeg"
              onChange={(e) => addFiles(e.target.files)}
              className="sr-only"
            />
          </label>

          {/* File Preview List (Section 5.2) */}
          {staged.length > 0 && (
            <div className="space-y-2">
              <div className="flex items-center justify-between text-xs text-ink-muted">
                <span>
                  {staged.length} file{staged.length > 1 ? "s" : ""} staged
                </span>
                <span className="font-mono tabular-nums">{formatBytes(totalSize)} total</span>
              </div>
              <div className="grid gap-2.5 sm:grid-cols-2">
                {staged.map((item, idx) => (
                  <div
                    key={`${item.file.name}-${idx}`}
                    className="flex items-center gap-3 rounded-lg border border-line bg-white p-2.5"
                  >
                    {item.previewUrl ? (
                      <img
                        src={item.previewUrl}
                        alt={item.file.name}
                        className="h-12 w-12 rounded-md border border-line object-cover shrink-0"
                      />
                    ) : (
                      <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-md bg-stone-100 text-ink-muted">
                        {item.file.name.toLowerCase().endsWith(".pdf") ? (
                          <FileText className="h-5 w-5 text-red-600" />
                        ) : (
                          <FileText className="h-5 w-5 text-blue-600" />
                        )}
                      </div>
                    )}
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-xs font-medium text-ink">{item.file.name}</p>
                      <div className="mt-1 flex items-center gap-2">
                        <Badge tone="neutral">
                          {item.file.name.split(".").pop()?.toUpperCase()}
                        </Badge>
                        <span className="text-[11px] font-mono text-ink-subtle tabular-nums">
                          {formatBytes(item.file.size)}
                        </span>
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={() => removeFile(idx)}
                      aria-label={`Remove ${item.file.name}`}
                      className="rounded-md p-1 text-ink-subtle hover:bg-stone-100 hover:text-red-600"
                    >
                      <X className="h-4 w-4" />
                    </button>
                  </div>
                ))}
              </div>
            </div>
          )}
        </Card>

        {/* Optional direct text input */}
        <Card className="p-5 space-y-3">
          <Field
            label="Or paste assignment instructions / existing draft directly"
            htmlFor="manual-text"
            hint="If you also uploaded files, any notes typed here will be appended to the extracted text."
          >
            <Textarea
              id="manual-text"
              name="manual_text"
              rows={5}
              placeholder="Paste questions, rubric notes, or your existing assignment draft here…"
              value={manualText}
              onChange={(e) => setManualText(e.target.value)}
            />
          </Field>
        </Card>

        {/* Extraction status & errors */}
        {error && (
          <div role="alert" className="flex items-start gap-2.5 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {busy && stageMsg && (
          <div
            role="status"
            aria-live="polite"
            className="flex items-center gap-3 rounded-xl border border-blue-200 bg-blue-50 px-4 py-3 text-sm text-blue-900"
          >
            <Loader2 className="h-4 w-4 animate-spin shrink-0 text-accent" />
            <span>{stageMsg}</span>
          </div>
        )}

        <div className="flex items-center justify-between pt-1">
          <p className="text-xs text-ink-subtle flex items-center gap-1.5">
            <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" />
            You will review and confirm the extracted brief before AI generates anything.
          </p>
          <Button type="submit" size="lg" disabled={busy}>
            {busy ? (
              <>
                <Loader2 className="h-4 w-4 animate-spin" />
                Processing…
              </>
            ) : (
              <>
                {staged.length ? "Upload, Extract & Analyze" : "Analyze Instructions"}
                <ArrowRight className="h-4 w-4" />
              </>
            )}
          </Button>
        </div>
      </form>
    </div>
  );
}

export default function NewAssignmentPage() {
  return (
    <Suspense fallback={<div className="p-8 text-sm text-ink-subtle">Loading…</div>}>
      <NewAssignmentInner />
    </Suspense>
  );
}
