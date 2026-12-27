"use client";

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  Copy,
  FilePlus2,
  FileText,
  FolderOpen,
  Pencil,
  Search,
  Sparkles,
  Trash2,
} from "lucide-react";
import { api } from "@/lib/api";
import type { ProjectSummary } from "@/lib/types";
import { formatDate, STATUS_META, TEMPLATE_CARDS } from "@/lib/utils";
import {
  Badge,
  Button,
  Card,
  ConfirmDialog,
  Field,
  Input,
  ModalDialog,
  Select,
} from "@/components/ui/primitives";

export default function DashboardPage() {
  const router = useRouter();
  const [projects, setProjects] = useState<ProjectSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");
  const [modeFilter, setModeFilter] = useState("all");
  const [error, setError] = useState("");
  const [busyId, setBusyId] = useState<number | null>(null);

  const [renameTarget, setRenameTarget] = useState<ProjectSummary | null>(null);
  const [renameValue, setRenameValue] = useState("");
  const [deleteTarget, setDeleteTarget] = useState<ProjectSummary | null>(null);

  const load = useCallback(async () => {
    try {
      const qs = new URLSearchParams();
      if (search.trim()) qs.set("search", search.trim());
      if (statusFilter !== "all") qs.set("status", statusFilter);
      if (modeFilter !== "all") qs.set("mode", modeFilter);
      const data = await api<ProjectSummary[]>(`/api/projects?${qs.toString()}`);
      setProjects(data);
      setError("");
    } catch (e: any) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  }, [search, statusFilter, modeFilter]);

  useEffect(() => {
    const t = setTimeout(load, 150);
    return () => clearTimeout(t);
  }, [load]);

  const handleRenameSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!renameTarget || !renameValue.trim()) return;
    setBusyId(renameTarget.id);
    try {
      await api(`/api/projects/${renameTarget.id}`, {
        method: "PATCH",
        json: { title: renameValue.trim() },
      });
      setRenameTarget(null);
      await load();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusyId(null);
    }
  };

  const handleDuplicate = async (p: ProjectSummary) => {
    setBusyId(p.id);
    try {
      await api(`/api/projects/${p.id}/duplicate`, { method: "POST" });
      await load();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusyId(null);
    }
  };

  const handleDeleteConfirm = async () => {
    if (!deleteTarget) return;
    setBusyId(deleteTarget.id);
    try {
      await api(`/api/projects/${deleteTarget.id}`, { method: "DELETE" });
      setDeleteTarget(null);
      await load();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusyId(null);
    }
  };

  const startFromTemplate = (templateId: string) => {
    router.push(`/new?template=${encodeURIComponent(templateId)}`);
  };

  return (
    <div className="mx-auto max-w-5xl px-6 py-8 lg:px-10">
      {/* Header */}
      <header className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-ink">Assignments</h1>
          <p className="mt-1 text-sm text-ink-muted">
            Manage assignment drafts, inspect extracted briefs, and export submission-ready DOCX and PDF files.
          </p>
        </div>
        <Link href="/new">
          <Button size="lg">
            <FilePlus2 className="h-4 w-4" />
            New Assignment
          </Button>
        </Link>
      </header>

      {/* Quick access to templates (Section 5.1) */}
      <section aria-labelledby="templates-heading" className="mt-8">
        <div className="mb-3 flex items-center justify-between">
          <h2 id="templates-heading" className="text-sm font-semibold text-ink">
            Start from a Document Template
          </h2>
          <span className="text-xs text-ink-subtle">Pre-configures layout, headings, and cover page</span>
        </div>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {TEMPLATE_CARDS.map((tpl) => (
            <button
              key={tpl.id}
              type="button"
              onClick={() => startFromTemplate(tpl.id)}
              className="group rounded-xl border border-line bg-paper p-4 text-left transition-colors hover:border-accent/60 hover:bg-white cursor-pointer"
            >
              <div className="flex items-center justify-between">
                <span className="text-sm font-semibold text-ink group-hover:text-accent">
                  {tpl.name}
                </span>
                <Sparkles className="h-3.5 w-3.5 text-ink-subtle group-hover:text-accent" />
              </div>
              <p className="mt-1.5 text-xs leading-relaxed text-ink-muted">{tpl.summary}</p>
              <div className="mt-3 flex items-center gap-2 text-[11px] font-mono text-ink-subtle">
                <span>{tpl.font}</span>
                <span>·</span>
                <span>{tpl.spacing}</span>
              </div>
            </button>
          ))}
        </div>
      </section>

      {/* Search & Filters (Section 5.1) */}
      <section aria-labelledby="recent-heading" className="mt-9">
        <div className="mb-3 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <h2 id="recent-heading" className="text-sm font-semibold text-ink">
            Recent Assignments{" "}
            <span className="ml-1 font-mono text-xs font-normal text-ink-subtle tabular-nums">
              ({projects.length})
            </span>
          </h2>
          <search className="flex flex-wrap items-center gap-2">
            <div className="relative flex-1 sm:w-64">
              <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-ink-subtle" />
              <Input
                type="search"
                aria-label="Search assignments"
                placeholder="Search title or subject…"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                className="pl-9"
              />
            </div>
            <Select
              aria-label="Filter by status"
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              className="w-36"
            >
              <option value="all">All statuses</option>
              <option value="draft">Draft</option>
              <option value="extracted">Extracted</option>
              <option value="analyzed">Analyzed</option>
              <option value="confirmed">Brief Confirmed</option>
              <option value="generated">Draft Ready</option>
              <option value="exported">Exported</option>
            </Select>
            <Select
              aria-label="Filter by generation mode"
              value={modeFilter}
              onChange={(e) => setModeFilter(e.target.value)}
              className="w-32"
            >
              <option value="all">All modes</option>
              <option value="auto">Auto</option>
              <option value="solve">Solve</option>
              <option value="rewrite">Rewrite</option>
              <option value="improve">Improve</option>
            </Select>
          </search>
        </div>

        {error && (
          <div role="alert" className="mb-4 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">
            {error}
          </div>
        )}

        <Card className="overflow-hidden">
          {loading ? (
            <div className="p-8 text-center text-sm text-ink-subtle">Loading assignments…</div>
          ) : projects.length === 0 ? (
            <div className="flex flex-col items-center justify-center px-6 py-14 text-center">
              <div className="flex h-11 w-11 items-center justify-center rounded-full bg-stone-100 text-ink-subtle">
                <FolderOpen className="h-5 w-5" />
              </div>
              <p className="mt-3 text-sm font-medium text-ink">
                {search || statusFilter !== "all" || modeFilter !== "all"
                  ? "No assignments match your current filter."
                  : "No assignments yet."}
              </p>
              <p className="mt-1 max-w-sm text-xs text-ink-muted">
                Upload a PDF, DOCX, or image of your assignment instructions to extract questions, draft structured answers, and export.
              </p>
              <Link href="/new" className="mt-4">
                <Button>
                  <FilePlus2 className="h-4 w-4" />
                  Create First Assignment
                </Button>
              </Link>
            </div>
          ) : (
            <div className="divide-y divide-line">
              {projects.map((p) => {
                const st = STATUS_META[p.status] || { label: p.status, tone: "neutral" as const };
                return (
                  <div
                    key={p.id}
                    className="flex flex-col gap-3 px-5 py-4 transition-colors hover:bg-stone-50/70 sm:flex-row sm:items-center sm:justify-between"
                  >
                    <Link href={`/projects/${p.id}`} className="min-w-0 flex-1 group">
                      <div className="flex items-center gap-2.5">
                        <FileText className="h-4 w-4 shrink-0 text-ink-subtle group-hover:text-accent" />
                        <span className="truncate text-sm font-semibold text-ink group-hover:text-accent">
                          {p.title}
                        </span>
                        <Badge tone={st.tone}>{st.label}</Badge>
                        {p.job_status === "running" && <Badge tone="info">Generating…</Badge>}
                      </div>
                      <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 pl-6 text-xs text-ink-muted">
                        <span>{p.subject || "No course specified"}</span>
                        <span>·</span>
                        <span className="capitalize">{p.generation_mode} mode</span>
                        <span>·</span>
                        <span className="font-mono tabular-nums">{p.section_count} sections</span>
                        <span>·</span>
                        <span className="font-mono tabular-nums">{p.export_count} exports</span>
                        <span>·</span>
                        <span>Updated {formatDate(p.updated_at)}</span>
                      </div>
                    </Link>

                    <div className="flex items-center gap-1.5 pl-6 sm:pl-0">
                      <Link href={`/projects/${p.id}`}>
                        <Button variant="secondary" size="sm">
                          Open
                        </Button>
                      </Link>
                      <Button
                        variant="ghost"
                        size="icon"
                        aria-label={`Rename ${p.title}`}
                        title="Rename"
                        disabled={busyId === p.id}
                        onClick={() => {
                          setRenameTarget(p);
                          setRenameValue(p.title);
                        }}
                      >
                        <Pencil className="h-3.5 w-3.5" />
                      </Button>
                      <Button
                        variant="ghost"
                        size="icon"
                        aria-label={`Duplicate ${p.title}`}
                        title="Duplicate"
                        disabled={busyId === p.id}
                        onClick={() => handleDuplicate(p)}
                      >
                        <Copy className="h-3.5 w-3.5" />
                      </Button>
                      <Button
                        variant="ghost"
                        size="icon"
                        aria-label={`Delete ${p.title}`}
                        title="Delete"
                        disabled={busyId === p.id}
                        className="text-red-600 hover:bg-red-50 hover:text-red-700"
                        onClick={() => setDeleteTarget(p)}
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </Button>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </Card>
      </section>

      {/* Rename Dialog */}
      <ModalDialog
        open={Boolean(renameTarget)}
        onClose={() => setRenameTarget(null)}
        title="Rename Assignment"
        description="Update the display title for this assignment project."
      >
        <form onSubmit={handleRenameSubmit} className="space-y-4">
          <Field label="Assignment title" htmlFor="rename-input">
            <Input
              id="rename-input"
              name="title"
              value={renameValue}
              onChange={(e) => setRenameValue(e.target.value)}
              required
              autoFocus
            />
          </Field>
          <div className="flex justify-end gap-2">
            <Button variant="secondary" onClick={() => setRenameTarget(null)}>
              Cancel
            </Button>
            <Button type="submit" disabled={!renameValue.trim() || busyId !== null}>
              Save Title
            </Button>
          </div>
        </form>
      </ModalDialog>

      {/* Delete Confirmation Dialog */}
      <ConfirmDialog
        open={Boolean(deleteTarget)}
        onClose={() => setDeleteTarget(null)}
        onConfirm={handleDeleteConfirm}
        title="Delete assignment project?"
        description={`This permanently removes "${deleteTarget?.title || ""}", all uploaded source files, generated sections, and exported files.`}
        confirmLabel="Delete Project"
        destructive
        busy={busyId !== null}
      />
    </div>
  );
}
