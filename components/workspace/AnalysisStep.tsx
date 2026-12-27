"use client";

import React, { useEffect, useRef, useState } from "react";
import Link from "next/link";
import {
  AlertCircle,
  ArrowDown,
  ArrowRight,
  ArrowUp,
  BrainCircuit,
  CheckCircle2,
  ImagePlus,
  Plus,
  RefreshCw,
  Sparkles,
  Trash2,
} from "lucide-react";
import { API_BASE, api } from "@/lib/api";
import type { AssignmentBrief, AssignmentProject, BriefQuestion, DocSettings, StudentProfile } from "@/lib/types";
import {
  Badge,
  Button,
  Card,
  CheckboxField,
  Field,
  Input,
  Select,
  Textarea,
} from "@/components/ui/primitives";

const DELIVERABLE_OPTIONS = [
  { id: "sql_database", label: "SQL / Database (Query-First)" },
  { id: "programming_code", label: "Programming / Code" },
  { id: "math_algorithm", label: "Math / Algorithms" },
  { id: "case_study_analysis", label: "Case Study Analysis" },
  { id: "essay_theory", label: "Academic Essay / Theory" },
  { id: "short_answer_practical", label: "Practical / Short Answer" },
  { id: "mixed", label: "Mixed Deliverables" },
] as const;

const DELIVERABLE_LABEL_MAP: Record<string, string> = Object.fromEntries(
  DELIVERABLE_OPTIONS.map((d) => [d.id, d.label])
);

const MODES = [
  {
    id: "auto",
    label: "Auto Detect",
    desc: "Use the analyzer's recommended mode based on your uploaded document.",
  },
  {
    id: "solve",
    label: "Solve",
    desc: "Answer each question in order following word limits, task verbs, and terminology.",
  },
  {
    id: "rewrite",
    label: "Rewrite",
    desc: "Improve clarity, grammar, and academic flow without changing intended meaning.",
  },
  {
    id: "improve",
    label: "Improve",
    desc: "Expand incomplete sections, strengthen tone, and close gaps against instructions.",
  },
] as const;

export function AnalysisStep({
  project,
  runAction,
  goToStep,
}: {
  project: AssignmentProject;
  runAction: (label: string, fn: () => Promise<any>, nextStep?: string) => Promise<any>;
  goToStep: (step: string) => void;
}) {
  const [brief, setBrief] = useState<AssignmentBrief | null>(project.brief);
  const [mode, setMode] = useState<AssignmentProject["generation_mode"]>(project.generation_mode);
  const [submittedBy, setSubmittedBy] = useState(project.doc_settings?.student_name || "");
  const [rollNo, setRollNo] = useState(project.doc_settings?.student_id || "");
  const [saveAsDefault, setSaveAsDefault] = useState(false);
  const [profiles, setProfiles] = useState<StudentProfile[]>([]);
  const [selectedProfileId, setSelectedProfileId] = useState<string>("");
  const logoInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    api<StudentProfile[]>("/api/profiles").then(setProfiles).catch(() => {});
  }, []);

  const applyProfile = (profId: string) => {
    setSelectedProfileId(profId);
    const p = profiles.find((x) => String(x.id) === profId);
    if (!p || !brief) return;
    setSubmittedBy(p.student_name);
    setRollNo(p.student_id);
    if (p.institution) update("institution", p.institution);
    if (p.department) update("department", p.department);
    if (p.section && !brief.section) update("section", p.section);
    if (p.semester && !brief.semester) update("semester", p.semester);
    if (p.logo_filename) {
      api(`/api/projects/${project.id}`, {
        method: "PATCH",
        json: {
          doc_settings: {
            ...(project.doc_settings || {}),
            student_name: p.student_name,
            student_id: p.student_id,
            institution: p.institution || project.doc_settings?.institution || "",
            department: p.department || project.doc_settings?.department || "",
            logo_filename: p.logo_filename,
          },
        },
      }).catch(() => {});
    }
  };

  useEffect(() => {
    setBrief(project.brief);
    setMode(project.generation_mode);
    setSubmittedBy(project.doc_settings?.student_name || "");
    setRollNo(project.doc_settings?.student_id || "");
  }, [project.brief, project.generation_mode, project.doc_settings]);

  if (!brief) {
    return (
      <Card className="p-10 text-center space-y-3">
        <h2 className="text-base font-semibold text-ink">Assignment not analyzed yet</h2>
        <p className="mx-auto max-w-md text-sm text-ink-muted">
          Review your uploaded source text first, then run the Assignment Analyzer to auto-extract course code, subject, section, and questions.
        </p>
        <div className="pt-2 flex justify-center gap-2">
          <Button variant="secondary" onClick={() => goToStep("source")}>
            Go to Source Text
          </Button>
          {project.extracted_text.trim() && (
            <Button
              onClick={() =>
                runAction("Analyzing assignment", () =>
                  api(`/api/projects/${project.id}/analyze`, { method: "POST" })
                )
              }
            >
              Run Assignment Analysis
            </Button>
          )}
        </div>
      </Card>
    );
  }

  const update = <K extends keyof AssignmentBrief>(key: K, val: AssignmentBrief[K]) => {
    setBrief((prev) => (prev ? { ...prev, [key]: val } : prev));
  };

  const updateQuestion = (idx: number, key: keyof BriefQuestion, val: string) => {
    update(
      "questions",
      brief.questions.map((q, i) => (i === idx ? { ...q, [key]: val } : q))
    );
  };

  const moveQuestion = (idx: number, delta: -1 | 1) => {
    const nextIdx = idx + delta;
    if (nextIdx < 0 || nextIdx >= brief.questions.length) return;
    const copy = [...brief.questions];
    const [item] = copy.splice(idx, 1);
    copy.splice(nextIdx, 0, item);
    update("questions", copy);
  };

  const handleLogoUpload = async (files: FileList | null) => {
    const file = files?.[0];
    if (!file) return;
    await runAction("Uploading university logo", async () => {
      const fd = new FormData();
      fd.append("file", file);
      await api(`/api/projects/${project.id}/logo`, { method: "POST", body: fd });
    });
    if (logoInputRef.current) logoInputRef.current.value = "";
  };

  const persistAll = async () => {
    const mergedDocSettings: DocSettings = {
      ...(project.doc_settings || {}),
      institution: brief.institution || project.doc_settings?.institution || "",
      department: brief.department || project.doc_settings?.department || "",
      course_code: brief.course_code || project.doc_settings?.course_code || "",
      course: brief.subject || project.doc_settings?.course || "",
      section: brief.section || project.doc_settings?.section || "",
      semester: brief.semester || project.doc_settings?.semester || "",
      instructor: brief.instructor || project.doc_settings?.instructor || "",
      date: brief.submission_date || project.doc_settings?.date || "",
      student_name: submittedBy.trim(),
      student_id: rollNo.trim(),
      citation_style: brief.citation_style || project.doc_settings?.citation_style || "APA",
    };

    await api(`/api/projects/${project.id}`, {
      method: "PATCH",
      json: { generation_mode: mode, doc_settings: mergedDocSettings },
    });
    await api(`/api/projects/${project.id}/brief`, {
      method: "PUT",
      json: { brief },
    });

    if (saveAsDefault) {
      await api("/api/settings", {
        method: "PUT",
        json: {
          default_student_details: {
            institution: mergedDocSettings.institution || "",
            department: mergedDocSettings.department || "",
            student_name: submittedBy.trim(),
            student_id: rollNo.trim(),
            section: mergedDocSettings.section || "",
            semester: mergedDocSettings.semester || "",
            logo_filename: project.doc_settings?.logo_filename || "",
          },
        },
      });
    }
  };

  const handleConfirmAndGenerate = () =>
    runAction(
      "Confirming details & generating HEC-formatted draft",
      async () => {
        await persistAll();
        await api(`/api/projects/${project.id}/generate`, { method: "POST" });
      },
      "editor"
    );

  const handleSaveBriefOnly = () => runAction("Confirming brief & details", persistAll);

  const logoUrl = project.doc_settings?.logo_filename
    ? `${API_BASE}/api/assets/${encodeURIComponent(project.doc_settings.logo_filename)}`
    : null;

  const isAiAnalyzed = brief.analysis_source === "ai";

  return (
    <div className="space-y-6">
      {/* AI Assignment Analysis Overview Banner */}
      <Card
        className={`p-4 sm:p-5 ${
          isAiAnalyzed
            ? "border-emerald-200 bg-emerald-50/40"
            : "border-indigo-200 bg-indigo-50/30"
        }`}
      >
        <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
          <div className="space-y-1.5 min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <BrainCircuit className="h-4 w-4 text-accent shrink-0" />
              <h2 className="text-sm font-semibold text-ink">AI Assignment Analysis</h2>
              <Badge tone={isAiAnalyzed ? "success" : "warn"}>
                {isAiAnalyzed
                  ? `AI Analyzed · ${brief.analysis_model || "Gemini"}`
                  : "Offline Heuristic Parser"}
              </Badge>
              {brief.deliverable_type && (
                <Badge tone="info">
                  Output: {DELIVERABLE_LABEL_MAP[brief.deliverable_type] || brief.deliverable_type}
                </Badge>
              )}
            </div>
            {brief.ai_summary && (
              <p className="text-xs leading-relaxed text-ink">{brief.ai_summary}</p>
            )}
            {brief.mode_reason && (
              <p className="text-xs text-ink-muted">
                <strong className="text-ink">Recommended mode ({brief.recommended_mode}):</strong>{" "}
                {brief.mode_reason}
              </p>
            )}
            {brief.analysis_note && !isAiAnalyzed && (
              <p className="text-xs text-amber-900">
                {brief.analysis_note}{" "}
                <Link href="/settings" className="font-semibold text-accent underline">
                  Open Settings →
                </Link>
              </p>
            )}
          </div>
          <Button
            variant="secondary"
            size="sm"
            className="shrink-0"
            onClick={() =>
              runAction("Re-analyzing assignment with AI", () =>
                api(`/api/projects/${project.id}/analyze`, { method: "POST" })
              )
            }
          >
            <RefreshCw className="h-3.5 w-3.5" />
            Re-analyze with AI
          </Button>
        </div>
      </Card>

      {brief.missing_info.length > 0 && (
        <div className="flex items-start gap-3 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3.5 text-sm text-amber-950">
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" />
          <div>
            <p className="font-semibold">Confirm details before generating</p>
            <p className="mt-0.5 text-xs text-amber-900">
              Suggested details to review: {brief.missing_info.join(" · ")}.
            </p>
          </div>
        </div>
      )}

      <div className="grid gap-6 lg:grid-cols-12">
        {/* Left: Auto-Extracted Course Metadata + Submitted By & University Logo + Mode */}
        <div className="lg:col-span-5 space-y-5">
          {/* Auto-fetched Assignment Metadata */}
          <Card className="p-5 space-y-4">
            <div className="flex items-center justify-between">
              <div>
                <h2 className="text-sm font-semibold text-ink">Auto-Extracted Course Details</h2>
                <p className="mt-0.5 text-xs text-ink-muted">
                  Detected from your uploaded file. Edit any field to update the cover page.
                </p>
              </div>
              {project.brief_confirmed && <Badge tone="success">Confirmed</Badge>}
            </div>

            <Field label="Assignment title" htmlFor="brief-title">
              <Input
                id="brief-title"
                value={brief.title}
                onChange={(e) => update("title", e.target.value)}
              />
            </Field>

            <div className="grid grid-cols-2 gap-3">
              <Field label="Course code" htmlFor="brief-code">
                <Input
                  id="brief-code"
                  placeholder="e.g. CS-301"
                  value={brief.course_code || ""}
                  onChange={(e) => update("course_code", e.target.value)}
                />
              </Field>
              <Field label="Section / Class" htmlFor="brief-sec">
                <Input
                  id="brief-sec"
                  placeholder="e.g. BSCS-5A"
                  value={brief.section || ""}
                  onChange={(e) => update("section", e.target.value)}
                />
              </Field>
            </div>

            <Field label="Subject / Course title" htmlFor="brief-subject">
              <Input
                id="brief-subject"
                placeholder="e.g. Computer Networks"
                value={brief.subject}
                onChange={(e) => update("subject", e.target.value)}
              />
            </Field>

            <div className="grid grid-cols-2 gap-3">
              <Field label="Submitted To (Instructor)" htmlFor="brief-inst">
                <Input
                  id="brief-inst"
                  placeholder="e.g. Dr. Ahmed Khan"
                  value={brief.instructor || ""}
                  onChange={(e) => update("instructor", e.target.value)}
                />
              </Field>
              <Field label="Semester / Term" htmlFor="brief-sem">
                <Input
                  id="brief-sem"
                  placeholder="e.g. Fall 2026"
                  value={brief.semester || ""}
                  onChange={(e) => update("semester", e.target.value)}
                />
              </Field>
            </div>

            <div className="grid grid-cols-2 gap-3">
              <Field label="Word limit" htmlFor="brief-wl">
                <Input
                  id="brief-wl"
                  type="number"
                  min={0}
                  placeholder="Optional"
                  value={brief.word_limit ?? ""}
                  onChange={(e) =>
                    update("word_limit", e.target.value ? Number(e.target.value) : null)
                  }
                />
              </Field>
              <Field label="Citation style" htmlFor="brief-cs">
                <Input
                  id="brief-cs"
                  placeholder="APA, IEEE…"
                  value={brief.citation_style}
                  onChange={(e) => update("citation_style", e.target.value)}
                />
              </Field>
            </div>
            <Field label="Due / Submission date" htmlFor="brief-due">
              <Input
                id="brief-due"
                placeholder="e.g. December 30, 2026"
                value={brief.submission_date || ""}
                onChange={(e) => update("submission_date", e.target.value)}
              />
            </Field>

            {brief.task_verbs.length > 0 && (
              <div>
                <span className="block text-xs font-medium text-ink mb-1.5">Detected task verbs</span>
                <div className="flex flex-wrap gap-1.5">
                  {brief.task_verbs.map((v) => (
                    <Badge key={v} tone="info">
                      {v}
                    </Badge>
                  ))}
                </div>
              </div>
            )}
          </Card>

          {/* Submitted By & University Logo Card */}
          <Card className="p-5 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-sm font-semibold text-ink">Submitted By &amp; University Details</h2>
                <p className="mt-0.5 text-xs text-ink-muted">
                  Pick a saved student profile or enter details for the HEC cover page.
                </p>
              </div>
            </div>

            {profiles.length > 0 && (
              <Field label="Switch Student Profile" htmlFor="brief-prof-select">
                <Select
                  id="brief-prof-select"
                  value={selectedProfileId}
                  onChange={(e) => applyProfile(e.target.value)}
                >
                  <option value="">Select a saved student profile…</option>
                  {profiles.map((p) => (
                    <option key={p.id} value={String(p.id)}>
                      {p.label} {p.is_default ? "(Default)" : ""}
                    </option>
                  ))}
                </Select>
              </Field>
            )}

            {/* University Logo Uploader */}
            <div className="flex items-center gap-4 rounded-xl border border-line bg-stone-50/70 p-3">
              {logoUrl ? (
                <img
                  src={logoUrl}
                  alt="University logo"
                  className="h-14 w-14 rounded-lg border border-line bg-white object-contain p-1 shrink-0"
                />
              ) : (
                <div className="flex h-14 w-14 shrink-0 items-center justify-center rounded-lg border border-dashed border-stone-300 bg-white text-ink-subtle">
                  <ImagePlus className="h-5 w-5" />
                </div>
              )}
              <div className="min-w-0 flex-1 space-y-1.5">
                <p className="text-xs font-medium text-ink">University Logo</p>
                <div className="flex flex-wrap items-center gap-2">
                  <input
                    ref={logoInputRef}
                    type="file"
                    accept=".png,.jpg,.jpeg"
                    onChange={(e) => handleLogoUpload(e.target.files)}
                    className="sr-only"
                  />
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={() => logoInputRef.current?.click()}
                  >
                    <ImagePlus className="h-3.5 w-3.5" />
                    {logoUrl ? "Change Logo" : "Upload Logo"}
                  </Button>
                  {logoUrl && (
                    <Button
                      variant="ghost"
                      size="sm"
                      className="text-red-600 hover:bg-red-50"
                      onClick={() =>
                        runAction("Removing logo", () =>
                          api(`/api/projects/${project.id}/logo`, { method: "DELETE" })
                        )
                      }
                    >
                      Remove
                    </Button>
                  )}
                </div>
              </div>
            </div>

            <Field label="University / Institution Name" htmlFor="brief-uni">
              <Input
                id="brief-uni"
                placeholder="e.g. National University of Sciences & Technology (NUST)"
                value={brief.institution || project.doc_settings?.institution || ""}
                onChange={(e) => update("institution", e.target.value)}
              />
            </Field>

            <Field label="Department / Faculty" htmlFor="brief-dept">
              <Input
                id="brief-dept"
                placeholder="e.g. Department of Computer Science"
                value={brief.department || project.doc_settings?.department || ""}
                onChange={(e) => update("department", e.target.value)}
              />
            </Field>

            <div className="grid grid-cols-2 gap-3">
              <Field label="Submitted By (Student Name)" htmlFor="brief-sby">
                <Input
                  id="brief-sby"
                  placeholder="Your full name"
                  value={submittedBy}
                  onChange={(e) => setSubmittedBy(e.target.value)}
                />
              </Field>
              <Field label="Roll No. / Reg. No." htmlFor="brief-roll">
                <Input
                  id="brief-roll"
                  placeholder="e.g. 2024-CS-042"
                  value={rollNo}
                  onChange={(e) => setRollNo(e.target.value)}
                />
              </Field>
            </div>

            <CheckboxField
              checked={saveAsDefault}
              onChange={setSaveAsDefault}
              label="Save university & student details as default for future assignments"
            />
          </Card>

          {/* Generation Mode & Humanize */}
          <Card className="p-5 space-y-4">
            <fieldset className="space-y-2.5">
              <legend className="text-sm font-semibold text-ink">Generation Mode</legend>
              <p className="text-xs text-ink-muted">
                Analyzer recommends:{" "}
                <strong className="capitalize text-ink">{brief.recommended_mode}</strong>
              </p>

              <div className="space-y-2 pt-1">
                {MODES.map((m) => {
                  const selected = mode === m.id;
                  return (
                    <label
                      key={m.id}
                      className={`flex cursor-pointer items-start gap-3 rounded-lg border p-3 transition-colors ${
                        selected
                          ? "border-accent bg-accent-soft/50"
                          : "border-line bg-white hover:bg-stone-50"
                      }`}
                    >
                      <input
                        type="radio"
                        name="generation_mode"
                        value={m.id}
                        checked={selected}
                        onChange={() => setMode(m.id)}
                        className="mt-0.5 accent-accent"
                      />
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <span className="text-xs font-semibold text-ink">{m.label}</span>
                          {m.id === brief.recommended_mode && (
                            <Badge tone="info">Recommended</Badge>
                          )}
                        </div>
                        <p className="mt-0.5 text-xs text-ink-muted">{m.desc}</p>
                      </div>
                    </label>
                  );
                })}
              </div>
            </fieldset>

            <div className="rounded-lg border border-indigo-200/80 bg-indigo-50/40 p-3.5">
              <CheckboxField
                checked={brief.humanize}
                onChange={(v) => update("humanize", v)}
                label="Humanize output"
                description="Apply the blader/humanizer skill as a second pass to remove AI-sounding phrasing while keeping all facts, numbers, and structure intact."
              />
            </div>
          </Card>
        </div>

        {/* Right: Instructions & Editable Questions List */}
        <div className="lg:col-span-7 space-y-5">
          <Card className="p-5 space-y-4">
            <div className="flex items-center justify-between gap-2">
              <div>
                <h2 className="text-sm font-semibold text-ink">
                  Extracted Questions &amp; Sections ({brief.questions.length})
                </h2>
                <p className="mt-0.5 text-xs text-ink-muted">
                  Drafted section by section in order and formatted to HEC academic rules (Times New Roman 12pt, black, justified, centered tables &amp; figures).
                </p>
              </div>
              <Button
                variant="secondary"
                size="sm"
                onClick={() =>
                  update("questions", [
                    ...brief.questions,
                    { number: String(brief.questions.length + 1), text: "" },
                  ])
                }
              >
                <Plus className="h-3.5 w-3.5" />
                Add Question
              </Button>
            </div>

            {/* Deliverable Format & Shared Scenario / Schema Context */}
            <div className="rounded-xl border border-indigo-200/80 bg-indigo-50/30 p-3.5 space-y-3">
              <div className="grid gap-3 sm:grid-cols-2 sm:items-end">
                <Field
                  label="Detected Output / Deliverable Style"
                  htmlFor="brief-deliverable"
                >
                  <Select
                    id="brief-deliverable"
                    value={brief.deliverable_type || "mixed"}
                    onChange={(e) => update("deliverable_type", e.target.value)}
                  >
                    {DELIVERABLE_OPTIONS.map((opt) => (
                      <option key={opt.id} value={opt.id}>
                        {opt.label}
                      </option>
                    ))}
                  </Select>
                </Field>
                <p className="text-[11px] leading-relaxed text-ink-muted">
                  Tells the AI solver &amp; AI Critic whether to lead with runnable SQL/code + output tables,
                  verified math working, or academic prose.
                </p>
              </div>
              <Field
                label="Shared Scenario, Schema & Given Data (fed into every question)"
                htmlFor="brief-shared-ctx"
              >
                <Textarea
                  id="brief-shared-ctx"
                  rows={3}
                  placeholder="Database tables/column names, sample records, starter code, or scenario instructions shared across questions…"
                  value={brief.shared_context || ""}
                  onChange={(e) => update("shared_context", e.target.value)}
                  className="font-mono text-xs"
                />
              </Field>
            </div>

            <div className="space-y-3">
              {brief.questions.map((q, idx) => (
                <div
                  key={idx}
                  className="rounded-xl border border-line bg-stone-50/50 p-3.5 space-y-2.5"
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-xs font-medium text-ink-muted">No.</span>
                      <Input
                        aria-label={`Question ${idx + 1} number`}
                        value={q.number}
                        onChange={(e) => updateQuestion(idx, "number", e.target.value)}
                        className="h-7 w-20 font-mono text-xs"
                      />
                      {q.marks && <Badge tone="neutral">{q.marks} marks</Badge>}
                      {q.target_words && <Badge tone="info">~{q.target_words} words</Badge>}
                      {q.deliverable && <Badge tone="success">{q.deliverable}</Badge>}
                    </div>
                    <div className="flex items-center gap-1">
                      <Button
                        variant="ghost"
                        size="icon"
                        aria-label="Move question up"
                        disabled={idx === 0}
                        onClick={() => moveQuestion(idx, -1)}
                      >
                        <ArrowUp className="h-3.5 w-3.5" />
                      </Button>
                      <Button
                        variant="ghost"
                        size="icon"
                        aria-label="Move question down"
                        disabled={idx === brief.questions.length - 1}
                        onClick={() => moveQuestion(idx, 1)}
                      >
                        <ArrowDown className="h-3.5 w-3.5" />
                      </Button>
                      <Button
                        variant="ghost"
                        size="icon"
                        aria-label="Remove question"
                        disabled={brief.questions.length <= 1}
                        className="text-red-600 hover:bg-red-50"
                        onClick={() =>
                          update(
                            "questions",
                            brief.questions.filter((_, i) => i !== idx)
                          )
                        }
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </Button>
                    </div>
                  </div>
                  <Textarea
                    aria-label={`Question ${q.number} text`}
                    rows={3}
                    value={q.text}
                    onChange={(e) => updateQuestion(idx, "text", e.target.value)}
                    placeholder="Enter full question or section instructions…"
                  />
                  {q.hint && (
                    <p className="text-[11px] text-ink-muted">
                      <strong className="text-ink">AI Approach Hint:</strong> {q.hint}
                    </p>
                  )}
                </div>
              ))}
            </div>

            <div className="grid gap-4 sm:grid-cols-2 border-t border-line pt-4">
              <Field label="Instructions & rubric notes (one per line)" htmlFor="brief-instr">
                <Textarea
                  id="brief-instr"
                  rows={3}
                  value={brief.instructions.join("\n")}
                  onChange={(e) => update("instructions", e.target.value.split("\n"))}
                />
              </Field>
              <Field label="Tables, diagrams, or practical notes" htmlFor="brief-prac">
                <Textarea
                  id="brief-prac"
                  rows={3}
                  placeholder="e.g. Include comparison table for TCP vs UDP"
                  value={brief.practical_requirements.join("\n")}
                  onChange={(e) => update("practical_requirements", e.target.value.split("\n"))}
                />
              </Field>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line pt-4">
              <span className="flex items-center gap-1.5 text-xs text-ink-muted">
                <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" />
                User edits in unchanged sections are preserved.
              </span>
              <div className="flex items-center gap-2">
                <Button variant="secondary" onClick={handleSaveBriefOnly}>
                  Confirm Details Only
                </Button>
                <Button onClick={handleConfirmAndGenerate}>
                  <Sparkles className="h-4 w-4" />
                  {project.brief_confirmed
                    ? "Update & Generate Missing"
                    : "Confirm & Draft Assignment"}
                  <ArrowRight className="h-4 w-4" />
                </Button>
              </div>
            </div>
          </Card>
        </div>
      </div>
    </div>
  );
}
