"use client";

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  ClipboardCheck,
  FileDown,
  FileText,
  Loader2,
  PenSquare,
  Sliders,
} from "lucide-react";
import { api } from "@/lib/api";
import type { AssignmentProject } from "@/lib/types";
import { STATUS_META } from "@/lib/utils";
import { Badge } from "@/components/ui/primitives";
import { SourceStep } from "@/components/workspace/SourceStep";
import { AnalysisStep } from "@/components/workspace/AnalysisStep";
import { EditorStep } from "@/components/workspace/EditorStep";
import { DocumentSettingsStep } from "@/components/workspace/DocumentSettingsStep";
import { ExportStep } from "@/components/workspace/ExportStep";

const STEPS = [
  { id: "source", label: "Source & Extraction", icon: FileText },
  { id: "analysis", label: "Assignment Analysis", icon: ClipboardCheck },
  { id: "editor", label: "Assignment Editor", icon: PenSquare },
  { id: "document", label: "Document Settings", icon: Sliders },
  { id: "export", label: "Preview & Export", icon: FileDown },
] as const;

type StepId = (typeof STEPS)[number]["id"];

export default function ProjectWorkspacePage() {
  const { id } = useParams<{ id: string }>();
  const searchParams = useSearchParams();
  const initialParam = searchParams.get("step") as StepId | null;

  const [project, setProject] = useState<AssignmentProject | null>(null);
  const [step, setStepState] = useState<StepId>(
    initialParam && STEPS.some((s) => s.id === initialParam) ? initialParam : "source"
  );
  const setStep = useCallback((next: StepId) => {
    setStepState(next);
    if (typeof window !== "undefined") {
      const url = new URL(window.location.href);
      url.searchParams.set("step", next);
      window.history.replaceState(null, "", url.toString());
    }
  }, []);
  const [initializedStep, setInitializedStep] = useState(Boolean(initialParam));
  const [busyLabel, setBusyLabel] = useState("");
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      const data = await api<AssignmentProject>(`/api/projects/${id}`);
      setProject(data);
      setError("");
      if (!initializedStep) {
        if (data.status === "exported") setStep("export");
        else if (data.sections.length > 0) setStep("editor");
        else if (data.brief) setStep("analysis");
        else setStep("source");
        setInitializedStep(true);
      }
    } catch (e: any) {
      setError(e.message);
    }
  }, [id, initializedStep]);

  useEffect(() => {
    load();
  }, [load]);

  // Poll while LangGraph generation background job is running
  useEffect(() => {
    if (project?.job_status !== "running") return;
    const timer = setInterval(load, 1500);
    return () => clearInterval(timer);
  }, [project?.job_status, load]);

  const runAction = async (label: string, fn: () => Promise<any>, nextStep?: string) => {
    setBusyLabel(label);
    setError("");
    try {
      const res = await fn();
      await load();
      if (nextStep && STEPS.some((s) => s.id === nextStep)) {
        setStep(nextStep as StepId);
      }
      return res;
    } catch (e: any) {
      setError(e.message);
      return null;
    } finally {
      setBusyLabel("");
    }
  };

  if (!project) {
    return (
      <div className="mx-auto max-w-4xl px-6 py-12">
        {error ? (
          <div role="alert" className="rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-800">
            {error}
          </div>
        ) : (
          <div className="flex items-center gap-2 text-sm text-ink-muted">
            <Loader2 className="h-4 w-4 animate-spin" />
            Loading assignment workspace…
          </div>
        )}
      </div>
    );
  }

  const st = STATUS_META[project.status] || { label: project.status, tone: "neutral" as const };

  return (
    <div className="mx-auto max-w-[1360px] px-5 py-6 lg:px-8">
      {/* Workspace Top Bar */}
      <header className="mb-5 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="min-w-0">
          <Link
            href="/"
            className="inline-flex items-center gap-1 text-xs font-medium text-ink-muted hover:text-ink mb-1.5"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            All Assignments
          </Link>
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="truncate text-xl font-semibold tracking-tight text-ink">
              {project.title}
            </h1>
            <Badge tone={st.tone}>{st.label}</Badge>
            {project.brief?.humanize && <Badge tone="info">Humanize On</Badge>}
            {(busyLabel || project.job_status === "running") && (
              <span
                role="status"
                aria-live="polite"
                className="inline-flex items-center gap-1.5 rounded-full bg-accent-soft px-2.5 py-0.5 text-xs font-medium text-accent"
              >
                <Loader2 className="h-3 w-3 animate-spin" />
                {busyLabel || `Pipeline: ${project.job_stage || "generating"}`}
              </span>
            )}
          </div>
        </div>
      </header>

      {/* Workflow Stepper (accessible progress navigation) */}
      <nav
        aria-label="Assignment workflow"
        className="mb-6 flex gap-1.5 overflow-x-auto rounded-xl border border-line bg-paper p-1.5"
      >
        {STEPS.map((item, idx) => {
          const Icon = item.icon;
          const active = step === item.id;
          const completed =
            (item.id === "source" && Boolean(project.extracted_text.trim())) ||
            (item.id === "analysis" && project.brief_confirmed) ||
            (item.id === "editor" &&
              project.sections.length > 0 &&
              project.sections.every((s) => Boolean((s.edited_text || s.generated_text).trim()))) ||
            (item.id === "export" && project.exports.length > 0);

          return (
            <button
              key={item.id}
              type="button"
              aria-current={active ? "step" : undefined}
              onClick={() => setStep(item.id)}
              className={`flex flex-1 min-w-[155px] items-center justify-center gap-2 rounded-lg px-3 py-2 text-xs font-medium transition-colors cursor-pointer ${
                active
                  ? "bg-accent text-white shadow-sm"
                  : "text-ink-muted hover:bg-stone-100 hover:text-ink"
              }`}
            >
              {completed && !active ? (
                <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-emerald-600" />
              ) : (
                <Icon className="h-3.5 w-3.5 shrink-0" />
              )}
              <span className="truncate">
                {idx + 1}. {item.label}
              </span>
            </button>
          );
        })}
      </nav>

      {/* Global Error Banner */}
      {error && (
        <div
          role="alert"
          className="mb-5 flex items-start gap-2.5 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800"
        >
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {/* Active Workflow View */}
      {step === "source" && <SourceStep project={project} runAction={runAction} />}
      {step === "analysis" && (
        <AnalysisStep
          project={project}
          runAction={runAction}
          goToStep={(s) => setStep(s as StepId)}
        />
      )}
      {step === "editor" && (
        <EditorStep
          project={project}
          runAction={runAction}
          goToStep={(s) => setStep(s as StepId)}
        />
      )}
      {step === "document" && <DocumentSettingsStep project={project} runAction={runAction} />}
      {step === "export" && (
        <ExportStep
          project={project}
          runAction={runAction}
          goToStep={(s) => setStep(s as StepId)}
        />
      )}
    </div>
  );
}
