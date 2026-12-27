"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  Bold,
  CheckCircle2,
  Circle,
  Code2,
  Columns2,
  Eye,
  Heading2,
  ImagePlus,
  List,
  ListOrdered,
  Loader2,
  PencilLine,
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  ShieldCheck,
  Sparkles,
  Table2,
  Trash2,
  Wand2,
} from "lucide-react";
import { api } from "@/lib/api";
import type { AssignmentProject, AssignmentSection } from "@/lib/types";
import { RenderedMarkdown } from "@/components/DocumentPreview";
import {
  Badge,
  Button,
  Card,
  CheckboxField,
  ConfirmDialog,
  Field,
  Input,
  Select,
  Textarea,
} from "@/components/ui/primitives";

export function EditorStep({
  project,
  runAction,
  goToStep,
}: {
  project: AssignmentProject;
  runAction: (label: string, fn: () => Promise<any>, nextStep?: string) => Promise<any>;
  goToStep: (step: string) => void;
}) {
  const [selectedId, setSelectedId] = useState<number | null>(project.sections[0]?.id ?? null);
  const [drafts, setDrafts] = useState<Record<number, string>>({});
  const [headings, setHeadings] = useState<Record<number, string>>({});
  const [viewMode, setViewMode] = useState<"edit" | "split" | "preview">("edit");
  const [autoSaving, setAutoSaving] = useState(false);
  const [verification, setVerification] = useState<{
    solvers: string[];
    summary_block: string;
    qa_errors: string[];
    passed: boolean;
  } | null>(null);
  const [showGroundTruth, setShowGroundTruth] = useState(false);

  // AI adjustment options for single-section regeneration
  const [tone, setTone] = useState("");
  const [detail, setDetail] = useState("");
  const [lengthAdj, setLengthAdj] = useState("");
  const [customInstr, setCustomInstr] = useState("");
  const [regenHumanize, setRegenHumanize] = useState(Boolean(project.brief?.humanize));

  // Confirmations (native modal dialogs)
  const [confirmRegen, setConfirmRegen] = useState(false);
  const [confirmRegenAll, setConfirmRegenAll] = useState(false);
  const [confirmDeleteSec, setConfirmDeleteSec] = useState<AssignmentSection | null>(null);
  const editorRef = useRef<HTMLTextAreaElement>(null);
  const imageUploadRef = useRef<HTMLInputElement>(null);

  const handleInsertImage = async (files: FileList | null) => {
    const file = files?.[0];
    if (!file || !currentSection) return;
    await runAction("Uploading centered image", async () => {
      const fd = new FormData();
      fd.append("file", file);
      const res = await api<{ markdown: string }>(`/api/projects/${project.id}/images`, {
        method: "POST",
        body: fd,
      });
      if (res?.markdown) {
        insertSnippet(res.markdown);
      }
    });
    if (imageUploadRef.current) imageUploadRef.current.value = "";
  };

  const isGenerating = project.job_status === "running";

  const currentSection = useMemo(() => {
    if (!project.sections.length) return null;
    return project.sections.find((s) => s.id === selectedId) || project.sections[0];
  }, [project.sections, selectedId]);

  // Fetch Python-verified ground truth for the active section
  useEffect(() => {
    if (!currentSection) {
      setVerification(null);
      return;
    }
    let alive = true;
    api<{ solvers: string[]; summary_block: string; qa_errors: string[]; passed: boolean }>(
      `/api/projects/${project.id}/sections/${currentSection.id}/verification`
    )
      .then((res) => {
        if (alive) setVerification(res);
      })
      .catch(() => {
        if (alive) setVerification(null);
      });
    return () => {
      alive = false;
    };
  }, [project.id, currentSection?.id, currentSection?.updated_at]);

  // Debounced auto-save (1.5s after typing stops) so edits are never lost
  const curId = currentSection?.id;
  const curServerText = currentSection ? (currentSection.edited_text || currentSection.generated_text || "") : "";
  const curActiveText = curId !== undefined ? (drafts[curId] ?? curServerText) : "";
  const curActiveHeading = curId !== undefined ? (headings[curId] ?? currentSection?.heading ?? "") : "";
  const curDirty = Boolean(
    currentSection && (curActiveText !== curServerText || curActiveHeading !== currentSection.heading)
  );

  useEffect(() => {
    if (!curDirty || !curId || isGenerating) return;
    const timer = setTimeout(async () => {
      setAutoSaving(true);
      try {
        await api(`/api/projects/${project.id}/sections/${curId}`, {
          method: "PUT",
          json: { edited_text: curActiveText, heading: curActiveHeading },
        });
      } catch {
        // manual Save button still available if network fails
      } finally {
        setAutoSaving(false);
      }
    }, 1500);
    return () => clearTimeout(timer);
  }, [curDirty, curId, curActiveText, curActiveHeading, isGenerating, project.id]);

  // Ctrl+S / Cmd+S keyboard shortcut to save immediately
  const handleManualSave = useCallback(() => {
    if (!currentSection) return;
    runAction("Saving section", async () => {
      await api(`/api/projects/${project.id}/sections/${currentSection.id}`, {
        method: "PUT",
        json: { edited_text: curActiveText, heading: curActiveHeading },
      });
      setDrafts((d) => {
        const copy = { ...d };
        delete copy[currentSection.id];
        return copy;
      });
      setHeadings((h) => {
        const copy = { ...h };
        delete copy[currentSection.id];
        return copy;
      });
    });
  }, [currentSection, curActiveText, curActiveHeading, project.id, runAction]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
        e.preventDefault();
        if (curDirty) handleManualSave();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [curDirty, handleManualSave]);

  if (!project.sections.length) {
    return (
      <Card className="p-10 text-center space-y-3">
        <h2 className="text-base font-semibold text-ink">No sections created yet</h2>
        <p className="mx-auto max-w-md text-sm text-ink-muted">
          Confirm the extracted assignment brief first to create structured sections and generate content.
        </p>
        <div className="pt-2">
          <Button onClick={() => goToStep("analysis")}>Go to Assignment Analysis</Button>
        </div>
      </Card>
    );
  }

  const sec = currentSection!;
  const serverText = sec.edited_text || sec.generated_text || "";
  const activeText = drafts[sec.id] ?? serverText;
  const activeHeading = headings[sec.id] ?? sec.heading;
  const isDirty = activeText !== serverText || activeHeading !== sec.heading;

  const totalWords = project.sections.reduce((acc, s) => {
    const t = drafts[s.id] ?? (s.edited_text || s.generated_text || "");
    const w = t.trim() ? t.trim().split(/\s+/).length : 0;
    return acc + w;
  }, 0);
  const answeredCount = project.sections.filter((s) => {
    const t = drafts[s.id] ?? (s.edited_text || s.generated_text || "");
    return Boolean(t.trim());
  }).length;
  const wordLimit = project.brief?.word_limit || null;
  const secWords = activeText.trim() ? activeText.trim().split(/\s+/).length : 0;

  const insertSnippet = (snippet: string) => {
    const el = editorRef.current;
    if (!el) {
      setDrafts((d) => ({ ...d, [sec.id]: activeText + snippet }));
      return;
    }
    const start = el.selectionStart ?? activeText.length;
    const end = el.selectionEnd ?? activeText.length;
    const next = activeText.slice(0, start) + snippet + activeText.slice(end);
    setDrafts((d) => ({ ...d, [sec.id]: next }));
    requestAnimationFrame(() => {
      el.focus();
      el.setSelectionRange(start + snippet.length, start + snippet.length);
    });
  };

  const handleSaveSection = handleManualSave;

  const executeRegenerate = () =>
    runAction("Regenerating section", async () => {
      setConfirmRegen(false);
      await api(`/api/projects/${project.id}/sections/${sec.id}/regenerate`, {
        method: "POST",
        json: {
          tone,
          detail,
          length: lengthAdj,
          instruction: customInstr,
          humanize: regenHumanize,
        },
      });
      setDrafts((d) => {
        const copy = { ...d };
        delete copy[sec.id];
        return copy;
      });
    });

  const handleReorder = (idx: number, delta: -1 | 1) => {
    const nextIdx = idx + delta;
    if (nextIdx < 0 || nextIdx >= project.sections.length) return;
    const ids = project.sections.map((s) => s.id);
    const [moved] = ids.splice(idx, 1);
    ids.splice(nextIdx, 0, moved);
    runAction("Reordering sections", () =>
      api(`/api/projects/${project.id}/sections/reorder`, {
        method: "POST",
        json: { section_ids: ids },
      })
    );
  };

  return (
    <div className="grid gap-5 xl:grid-cols-12">
      {/* Left Pane: Section Navigation & Completion Indicators */}
      <aside className="xl:col-span-3 space-y-4">
        <Card className="p-4 space-y-3">
          <div className="flex items-center justify-between">
            <h2 className="text-xs font-semibold uppercase tracking-wide text-ink-muted">
              Sections ({answeredCount}/{project.sections.length})
            </h2>
            <Button
              variant="ghost"
              size="sm"
              className="h-7 px-2 text-xs"
              onClick={() =>
                runAction("Adding section", () =>
                  api(`/api/projects/${project.id}/sections`, { method: "POST", json: {} })
                )
              }
            >
              <Plus className="h-3.5 w-3.5" />
              Add
            </Button>
          </div>

          <div className="space-y-1">
            {project.sections.map((s, idx) => {
              const active = s.id === sec.id;
              const hasContent = Boolean((drafts[s.id] ?? (s.edited_text || s.generated_text)).trim());
              return (
                <div
                  key={s.id}
                  className={`group flex items-center gap-1 rounded-lg px-2 py-1.5 transition-colors ${
                    active ? "bg-accent-soft text-accent" : "hover:bg-stone-100 text-ink"
                  }`}
                >
                  <button
                    type="button"
                    onClick={() => setSelectedId(s.id)}
                    className="flex min-w-0 flex-1 items-center gap-2 text-left"
                  >
                    {s.status === "generating" ? (
                      <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-accent" />
                    ) : s.status === "error" ? (
                      <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-red-600" />
                    ) : hasContent ? (
                      <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-emerald-600" />
                    ) : (
                      <Circle className="h-3.5 w-3.5 shrink-0 text-stone-300" />
                    )}
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center justify-between gap-1.5">
                        <p className="truncate text-xs font-medium">
                          {s.heading || `Question ${s.question_number}`}
                        </p>
                        {typeof s.ai_score === "number" && (
                          <span
                            className={`shrink-0 rounded px-1.5 py-0.5 font-mono text-[10px] font-semibold tabular-nums ${
                              s.ai_score >= 9
                                ? "bg-emerald-100 text-emerald-800"
                                : s.ai_score >= 7.5
                                  ? "bg-indigo-100 text-indigo-800"
                                  : "bg-amber-100 text-amber-900"
                            }`}
                          >
                            {s.ai_score.toFixed(1)}/10
                          </span>
                        )}
                      </div>
                      <p className="text-[11px] font-mono text-ink-subtle tabular-nums">
                        {s.word_count} words
                        {s.warnings.length > 0 ? ` · ${s.warnings.length} warn` : ""}
                      </p>
                    </div>
                  </button>
                  <div className="hidden group-hover:flex items-center">
                    <button
                      type="button"
                      aria-label="Move section up"
                      disabled={idx === 0}
                      onClick={() => handleReorder(idx, -1)}
                      className="p-0.5 text-ink-subtle hover:text-ink disabled:opacity-30"
                    >
                      <ArrowUp className="h-3 w-3" />
                    </button>
                    <button
                      type="button"
                      aria-label="Move section down"
                      disabled={idx === project.sections.length - 1}
                      onClick={() => handleReorder(idx, 1)}
                      className="p-0.5 text-ink-subtle hover:text-ink disabled:opacity-30"
                    >
                      <ArrowDown className="h-3 w-3" />
                    </button>
                  </div>
                </div>
              );
            })}
          </div>

          <div className="border-t border-line pt-3 space-y-2.5">
            <div className="flex items-center justify-between text-xs">
              <span className="text-ink-muted">Total words</span>
              <span className="font-mono font-semibold text-ink tabular-nums">
                {totalWords}
                {wordLimit ? ` / ${wordLimit}` : ""}
              </span>
            </div>
            {wordLimit && (
              <div className="h-1.5 w-full overflow-hidden rounded-full bg-stone-200">
                <div
                  className={`h-full rounded-full transition-all ${
                    totalWords > wordLimit * 1.2 ? "bg-amber-500" : "bg-accent"
                  }`}
                  style={{ width: `${Math.min(100, Math.round((totalWords / wordLimit) * 100))}%` }}
                />
              </div>
            )}

            <Button
              variant="secondary"
              size="sm"
              className="w-full"
              disabled={isGenerating}
              onClick={() =>
                runAction("Starting generation for pending sections", () =>
                  api(`/api/projects/${project.id}/generate`, { method: "POST" })
                )
              }
            >
              {isGenerating ? (
                <>
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  <span className="truncate">{project.job_stage || "Generating…"}</span>
                </>
              ) : (
                <>
                  <Sparkles className="h-3.5 w-3.5" />
                  Generate Missing Sections
                </>
              )}
            </Button>

            <Button
              variant="ghost"
              size="sm"
              className="w-full text-xs"
              disabled={isGenerating}
              onClick={() => setConfirmRegenAll(true)}
            >
              <RefreshCw className="h-3.5 w-3.5" />
              Regenerate All Sections
            </Button>

            {project.job_error && (
              <p className="rounded-lg bg-red-50 p-2 text-xs text-red-700">{project.job_error}</p>
            )}
          </div>
        </Card>
      </aside>

      {/* Center Pane: Document-Style Paper Canvas */}
      <div className="xl:col-span-6 space-y-3">
        <Card className="overflow-hidden">
          {/* Document toolbar */}
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line bg-stone-50/80 px-4 py-2.5">
            <div className="flex items-center gap-1">
              <Button
                variant="ghost"
                size="icon"
                title="Insert subheading"
                aria-label="Insert subheading"
                disabled={viewMode === "preview"}
                onClick={() => insertSnippet("\n## Subheading\n\n")}
              >
                <Heading2 className="h-4 w-4" />
              </Button>
              <Button
                variant="ghost"
                size="icon"
                title="Insert bold text"
                aria-label="Insert bold text"
                disabled={viewMode === "preview"}
                onClick={() => insertSnippet("**bold text**")}
              >
                <Bold className="h-4 w-4" />
              </Button>
              <Button
                variant="ghost"
                size="icon"
                title="Insert bullet list"
                aria-label="Insert bullet list"
                disabled={viewMode === "preview"}
                onClick={() => insertSnippet("\n- Point one\n- Point two\n")}
              >
                <List className="h-4 w-4" />
              </Button>
              <Button
                variant="ghost"
                size="icon"
                title="Insert numbered list"
                aria-label="Insert numbered list"
                disabled={viewMode === "preview"}
                onClick={() => insertSnippet("\n1. First step\n2. Second step\n")}
              >
                <ListOrdered className="h-4 w-4" />
              </Button>
              <Button
                variant="ghost"
                size="icon"
                title="Insert centered table"
                aria-label="Insert centered table"
                disabled={viewMode === "preview"}
                onClick={() =>
                  insertSnippet("\n| Criterion | Option A | Option B |\n| --- | --- | --- |\n| Detail | Value | Value |\n")
                }
              >
                <Table2 className="h-4 w-4" />
              </Button>
              <Button
                variant="ghost"
                size="icon"
                title="Insert code block"
                aria-label="Insert code block"
                disabled={viewMode === "preview"}
                onClick={() => insertSnippet("\n```kotlin\n// Code here\n```\n")}
              >
                <Code2 className="h-4 w-4" />
              </Button>
              <input
                ref={imageUploadRef}
                type="file"
                accept=".png,.jpg,.jpeg"
                onChange={(e) => handleInsertImage(e.target.files)}
                className="sr-only"
              />
              <Button
                variant="ghost"
                size="icon"
                title="Insert centered image / figure"
                aria-label="Insert centered image"
                disabled={viewMode === "preview"}
                onClick={() => imageUploadRef.current?.click()}
              >
                <ImagePlus className="h-4 w-4" />
              </Button>
            </div>

            <div className="flex items-center gap-2">
              <div className="inline-flex rounded-lg border border-line bg-white p-0.5 text-xs">
                <button
                  type="button"
                  onClick={() => setViewMode("edit")}
                  className={`inline-flex items-center gap-1 rounded-md px-2 py-1 font-medium ${
                    viewMode === "edit" ? "bg-accent text-white" : "text-ink-muted hover:text-ink"
                  }`}
                >
                  <PencilLine className="h-3 w-3" />
                  Edit
                </button>
                <button
                  type="button"
                  onClick={() => setViewMode("split")}
                  className={`inline-flex items-center gap-1 rounded-md px-2 py-1 font-medium ${
                    viewMode === "split" ? "bg-accent text-white" : "text-ink-muted hover:text-ink"
                  }`}
                >
                  <Columns2 className="h-3 w-3" />
                  Split
                </button>
                <button
                  type="button"
                  onClick={() => setViewMode("preview")}
                  className={`inline-flex items-center gap-1 rounded-md px-2 py-1 font-medium ${
                    viewMode === "preview" ? "bg-accent text-white" : "text-ink-muted hover:text-ink"
                  }`}
                >
                  <Eye className="h-3 w-3" />
                  Preview
                </button>
              </div>
              <Button size="sm" disabled={!isDirty || autoSaving} onClick={handleSaveSection}>
                {autoSaving ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Save className="h-3.5 w-3.5" />}
                {autoSaving ? "Saving…" : isDirty ? "Save" : "Saved"}
              </Button>
            </div>
          </div>

          {/* Paper Canvas */}
          <div className="bg-white p-6 sm:p-8 space-y-4">
            <Input
              aria-label="Section heading"
              value={activeHeading}
              onChange={(e) => setHeadings((h) => ({ ...h, [sec.id]: e.target.value }))}
              className="border-0 border-b border-line rounded-none px-0 text-xl font-serif font-semibold text-ink focus:border-accent h-11"
            />

            {sec.error && (
              <div role="alert" className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-800">
                Generation error: {sec.error}
              </div>
            )}

            {viewMode === "edit" ? (
              <Textarea
                ref={editorRef}
                aria-label="Section content"
                rows={18}
                value={activeText}
                onChange={(e) => setDrafts((d) => ({ ...d, [sec.id]: e.target.value }))}
                placeholder="Generated answer appears here. Edit freely — auto-saves after 1.5s (or Ctrl+S)."
                className="border-0 px-0 font-serif text-[15px] leading-relaxed focus:ring-0 resize-y min-h-[420px]"
              />
            ) : viewMode === "split" ? (
              <div className="grid gap-4 md:grid-cols-2 min-h-[420px]">
                <Textarea
                  ref={editorRef}
                  aria-label="Section content"
                  rows={18}
                  value={activeText}
                  onChange={(e) => setDrafts((d) => ({ ...d, [sec.id]: e.target.value }))}
                  placeholder="Write or edit markdown here…"
                  className="border border-line rounded-lg p-3 font-mono text-xs leading-relaxed resize-y min-h-[420px]"
                />
                <div className="overflow-y-auto rounded-lg border border-line bg-stone-50/40 p-4 max-h-[540px]">
                  <RenderedMarkdown
                    text={activeText}
                    fontClass="font-serif"
                    justify={(project.doc_settings?.alignment || "justify") === "justify"}
                    pureBlack={(project.doc_settings?.text_color || "black") === "black"}
                    centerTables={project.doc_settings?.center_tables !== false}
                    centerImages={project.doc_settings?.center_images !== false}
                  />
                </div>
              </div>
            ) : (
              <div className="min-h-[420px] py-2">
                <RenderedMarkdown
                  text={activeText}
                  fontClass="font-serif"
                  justify={(project.doc_settings?.alignment || "justify") === "justify"}
                  pureBlack={(project.doc_settings?.text_color || "black") === "black"}
                  centerTables={project.doc_settings?.center_tables !== false}
                  centerImages={project.doc_settings?.center_images !== false}
                />
              </div>
            )}

            <div className="flex flex-wrap items-center justify-between gap-2 border-t border-stone-100 pt-3 text-xs text-ink-subtle">
              <span className="font-mono tabular-nums">
                {secWords} words · auto-save on (Ctrl+S)
              </span>
              <div className="flex items-center gap-3">
                {sec.edited_text && <Badge tone="info">User Edited</Badge>}
                {sec.edited_text && sec.generated_text && (
                  <button
                    type="button"
                    onClick={() =>
                      runAction("Reverting to AI draft", async () => {
                        await api(`/api/projects/${project.id}/sections/${sec.id}/revert`, {
                          method: "POST",
                        });
                        setDrafts((d) => {
                          const copy = { ...d };
                          delete copy[sec.id];
                          return copy;
                        });
                      })
                    }
                    className="inline-flex items-center gap-1 text-ink-muted hover:text-ink"
                  >
                    <RotateCcw className="h-3.5 w-3.5" />
                    Revert to AI draft
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => setConfirmDeleteSec(sec)}
                  className="inline-flex items-center gap-1 text-red-600 hover:text-red-700"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                  Delete
                </button>
              </div>
            </div>
          </div>
        </Card>
      </div>

      {/* Right Pane: Prompt Reference, AI Actions & Quality Checks */}
      <aside className="xl:col-span-3 space-y-4">
        {/* Source Question Reference */}
        {sec.source_text && (
          <Card className="p-4 space-y-1.5">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-ink-muted">
              Question {sec.question_number} Prompt
            </h3>
            <p className="text-xs leading-relaxed text-ink whitespace-pre-wrap">
              {sec.source_text}
            </p>
          </Card>
        )}

        {/* AI Professor Critic Score & Iterative Self-Improvement Loop */}
        <Card className="border-indigo-200/80 bg-indigo-50/30 p-4 space-y-2.5">
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-ink">
              AI Critic Rating
            </h3>
            {typeof sec.ai_score === "number" ? (
              <Badge
                tone={sec.ai_score >= 9 ? "success" : sec.ai_score >= 7.5 ? "info" : "warn"}
              >
                {sec.ai_score.toFixed(1)} / 10
              </Badge>
            ) : (
              <Badge tone="neutral">Not rated</Badge>
            )}
          </div>

          {sec.ai_feedback && (sec.ai_feedback.strengths?.length || sec.ai_feedback.issues?.length) ? (
            <div className="space-y-1.5 text-[11px]">
              {sec.ai_feedback.matches_deliverable_type === false && (
                <p className="rounded bg-amber-100 px-2 py-1 font-medium text-amber-950">
                  Deliverable format mismatch detected — run improvement loop to rewrite in exact required format.
                </p>
              )}
              {sec.ai_feedback.strengths && sec.ai_feedback.strengths.length > 0 && (
                <p className="text-emerald-800">
                  <strong>Strength:</strong> {sec.ai_feedback.strengths[0]}
                </p>
              )}
              {sec.ai_feedback.issues && sec.ai_feedback.issues.length > 0 && (
                <ul className="space-y-1 text-amber-900 list-disc pl-4">
                  {sec.ai_feedback.issues.slice(0, 3).map((iss, idx) => (
                    <li key={idx}>{iss}</li>
                  ))}
                </ul>
              )}
              {typeof sec.ai_feedback.iterations === "number" && sec.ai_feedback.iterations > 0 && (
                <p className="font-mono text-[10px] text-ink-subtle">
                  Refined across {sec.ai_feedback.iterations} critic round{sec.ai_feedback.iterations === 1 ? "" : "s"}
                  {sec.ai_feedback.deliverable_type
                    ? ` · ${sec.ai_feedback.deliverable_type.replace(/_/g, " ")}`
                    : ""}
                </p>
              )}
            </div>
          ) : (
            <p className="text-[11px] text-ink-muted">
              Grade this section out of 10 against the question &amp; shared schema, and automatically loop fixes until 9+/10.
            </p>
          )}

          <Button
            variant="secondary"
            size="sm"
            className="w-full"
            disabled={isGenerating}
            onClick={() =>
              runAction("AI Critic rating & improving section in loop", async () => {
                if (isDirty) {
                  await api(`/api/projects/${project.id}/sections/${sec.id}`, {
                    method: "PUT",
                    json: { edited_text: activeText, heading: activeHeading },
                  });
                }
                await api(`/api/projects/${project.id}/sections/${sec.id}/critique-improve`, {
                  method: "POST",
                });
                setDrafts((d) => {
                  const copy = { ...d };
                  delete copy[sec.id];
                  return copy;
                });
              })
            }
          >
            <Sparkles className="h-3.5 w-3.5" />
            AI Rate &amp; Improve Loop
          </Button>
        </Card>

        {/* Section AI Actions (Regenerate + Adjust Tone/Detail/Length + Humanize) */}
        <Card className="p-4 space-y-3">
          <h3 className="text-xs font-semibold uppercase tracking-wide text-ink-muted">
            Section AI Actions
          </h3>

          <div className="grid grid-cols-2 gap-2">
            <Field label="Tone" htmlFor="adj-tone">
              <Select id="adj-tone" value={tone} onChange={(e) => setTone(e.target.value)} className="h-8 text-xs">
                <option value="">Default</option>
                <option value="formal academic">Formal Academic</option>
                <option value="concise technical">Concise Technical</option>
                <option value="explanatory clear">Clear &amp; Explanatory</option>
              </Select>
            </Field>
            <Field label="Detail" htmlFor="adj-detail">
              <Select id="adj-detail" value={detail} onChange={(e) => setDetail(e.target.value)} className="h-8 text-xs">
                <option value="">Default</option>
                <option value="concise overview">Concise</option>
                <option value="balanced with examples">Balanced</option>
                <option value="deep thorough analysis">In-Depth</option>
              </Select>
            </Field>
          </div>

          <Field label="Target length" htmlFor="adj-len">
            <Select id="adj-len" value={lengthAdj} onChange={(e) => setLengthAdj(e.target.value)} className="h-8 text-xs">
              <option value="">Follow brief target</option>
              <option value="shorter (around 30% tighter)">Shorter</option>
              <option value="longer (expand explanations and examples)">Longer</option>
            </Select>
          </Field>

          <Field label="Extra instruction (optional)" htmlFor="adj-inst">
            <Input
              id="adj-inst"
              placeholder="e.g. Add a comparison table"
              value={customInstr}
              onChange={(e) => setCustomInstr(e.target.value)}
              className="h-8 text-xs"
            />
          </Field>

          <CheckboxField
            checked={regenHumanize}
            onChange={setRegenHumanize}
            label="Humanize on regenerate"
          />

          <div className="space-y-2 pt-1">
            <Button
              variant="secondary"
              size="sm"
              className="w-full"
              disabled={isGenerating}
              onClick={() => {
                if (sec.edited_text || isDirty) setConfirmRegen(true);
                else executeRegenerate();
              }}
            >
              <RefreshCw className="h-3.5 w-3.5" />
              Regenerate Section
            </Button>

            <Button
              variant="subtle"
              size="sm"
              className="w-full"
              disabled={isGenerating || !activeText.trim()}
              onClick={() =>
                runAction("Humanizing section via blader/humanizer", async () => {
                  if (isDirty) {
                    await api(`/api/projects/${project.id}/sections/${sec.id}`, {
                      method: "PUT",
                      json: { edited_text: activeText, heading: activeHeading },
                    });
                  }
                  await api(`/api/projects/${project.id}/sections/${sec.id}/humanize`, {
                    method: "POST",
                  });
                  setDrafts((d) => {
                    const copy = { ...d };
                    delete copy[sec.id];
                    return copy;
                  });
                })
              }
            >
              <Wand2 className="h-3.5 w-3.5" />
              Humanize This Section
            </Button>
          </div>
        </Card>

        {/* Programmatically Verified Ground Truth (when math/graph/N-Queens/SQL schema solver matched) */}
        {verification && verification.solvers.length > 0 && (
          <Card className="border-emerald-200 bg-emerald-50/40 p-4 space-y-2">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-1.5 text-xs font-semibold text-emerald-900">
                <ShieldCheck className="h-4 w-4 text-emerald-600 shrink-0" />
                Programmatic Verification
              </div>
              <button
                type="button"
                onClick={() => setShowGroundTruth((v) => !v)}
                className="text-[11px] font-medium text-accent hover:underline"
              >
                {showGroundTruth ? "Hide" : "Inspect"}
              </button>
            </div>
            <p className="text-[11px] text-emerald-800">
              Exact {verification.solvers.join(", ").replace(/_/g, " ")} ground truth checked deterministically before drafting.
            </p>
            {showGroundTruth && (
              <pre className="max-h-56 overflow-auto rounded-lg border border-emerald-200 bg-white p-2.5 font-mono text-[10px] leading-relaxed text-ink whitespace-pre-wrap">
                {verification.summary_block}
              </pre>
            )}
          </Card>
        )}

        {/* Quality Checks Panel */}
        <Card className="p-4 space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-ink-muted">
              Quality Checks
            </h3>
            <button
              type="button"
              onClick={() =>
                runAction("Running quality checks", () =>
                  api(`/api/projects/${project.id}/quality-check`, { method: "POST" })
                )
              }
              className="text-[11px] font-medium text-accent hover:underline"
            >
              Re-check
            </button>
          </div>

          {sec.warnings.length === 0 ? (
            <div className="flex items-center gap-2 rounded-lg bg-emerald-50 px-3 py-2 text-xs text-emerald-800">
              <ShieldCheck className="h-4 w-4 shrink-0 text-emerald-600" />
              No warnings on this section.
            </div>
          ) : (
            <div className="space-y-2">
              <ul className="space-y-1.5">
                {sec.warnings.map((w, i) => (
                  <li
                    key={i}
                    className="flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50 px-2.5 py-2 text-xs text-amber-900"
                  >
                    <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-700" />
                    <span>{w}</span>
                  </li>
                ))}
              </ul>
              {sec.warnings.some((w) => w.startsWith("QA Audit:")) && (
                <Button
                  variant="subtle"
                  size="sm"
                  className="w-full"
                  disabled={isGenerating}
                  onClick={() =>
                    runAction("Auto-fixing QA audit issues", () =>
                      api(`/api/projects/${project.id}/sections/${sec.id}/regenerate`, {
                        method: "POST",
                        json: {
                          instruction:
                            "Fix all QA consistency issues strictly using the verified ground-truth numbers and tables: " +
                            sec.warnings.filter((w) => w.startsWith("QA Audit:")).join("; "),
                          humanize: false,
                        },
                      })
                    )
                  }
                >
                  <Sparkles className="h-3.5 w-3.5" />
                  Auto-Fix QA Issues
                </Button>
              )}
            </div>
          )}

          <Button size="sm" className="w-full" onClick={() => goToStep("document")}>
            Document Settings →
          </Button>
        </Card>
      </aside>

      {/* Confirm Overwrite User Edits */}
      <ConfirmDialog
        open={confirmRegen}
        onClose={() => setConfirmRegen(false)}
        onConfirm={executeRegenerate}
        title="Replace your edits in this section?"
        description="Regenerating will replace your current text for this section only. Your other sections remain untouched."
        confirmLabel="Regenerate Section"
      />

      {/* Confirm Overwrite All Sections */}
      <ConfirmDialog
        open={confirmRegenAll}
        onClose={() => setConfirmRegenAll(false)}
        onConfirm={() => {
          setConfirmRegenAll(false);
          runAction("Regenerating all sections with verified pipeline", () =>
            api(`/api/projects/${project.id}/generate?force=true`, { method: "POST" })
          );
        }}
        title="Regenerate all sections?"
        description="This re-drafts every section using your current AI model, programmatic verification layer, and Humanize setting, replacing previous drafts."
        confirmLabel="Regenerate All"
      />

      {/* Confirm Delete Section */}
      <ConfirmDialog
        open={Boolean(confirmDeleteSec)}
        onClose={() => setConfirmDeleteSec(null)}
        onConfirm={() => {
          if (!confirmDeleteSec) return;
          const targetId = confirmDeleteSec.id;
          setConfirmDeleteSec(null);
          runAction("Deleting section", () =>
            api(`/api/projects/${project.id}/sections/${targetId}`, { method: "DELETE" })
          );
        }}
        title="Delete this section?"
        description={`Remove "${confirmDeleteSec?.heading || ""}" from the assignment?`}
        confirmLabel="Delete Section"
        destructive
      />
    </div>
  );
}
