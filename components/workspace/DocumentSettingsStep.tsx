"use client";

import React, { useEffect, useRef, useState } from "react";
import { ArrowRight, CheckCircle2, ImagePlus, Save } from "lucide-react";
import { API_BASE, api } from "@/lib/api";
import type { AssignmentProject, DocSettings } from "@/lib/types";
import { TEMPLATE_CARDS } from "@/lib/utils";
import { DocumentPreview } from "@/components/DocumentPreview";
import {
  Button,
  Card,
  CheckboxField,
  Field,
  Input,
  Select,
  Textarea,
} from "@/components/ui/primitives";

export function DocumentSettingsStep({
  project,
  runAction,
}: {
  project: AssignmentProject;
  runAction: (label: string, fn: () => Promise<any>, nextStep?: string) => Promise<any>;
}) {
  const [cfg, setCfg] = useState<DocSettings>(project.doc_settings || {});
  const logoInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    setCfg(project.doc_settings || {});
  }, [project.doc_settings]);

  const set = <K extends keyof DocSettings>(key: K, val: DocSettings[K]) => {
    setCfg((prev) => ({ ...prev, [key]: val }));
  };

  const applyHecPreset = () => {
    setCfg((prev) => ({
      ...prev,
      template: "hec_standard",
      font: "Times New Roman",
      font_size: 12,
      heading_style: "hec",
      alignment: "justify",
      text_color: "black",
      line_spacing: 1.5,
      margin_cm: 2.54,
      center_tables: true,
      center_images: true,
      cover_page: true,
      page_numbers: true,
    }));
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

  const handleSave = (goExport: boolean) =>
    runAction(
      "Saving document settings",
      () =>
        api(`/api/projects/${project.id}`, {
          method: "PATCH",
          json: { doc_settings: cfg },
        }),
      goExport ? "export" : undefined
    );

  const logoUrl = cfg.logo_filename
    ? `${API_BASE}/api/assets/${encodeURIComponent(cfg.logo_filename)}`
    : null;

  return (
    <div className="grid gap-6 lg:grid-cols-12">
      {/* Left: Full Configurable HEC & Academic Document Settings */}
      <div className="lg:col-span-7 space-y-5">
        {/* Template Selector */}
        <Card className="p-5 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-semibold text-ink">Document Template &amp; HEC Preset</h2>
              <p className="mt-0.5 text-xs text-ink-muted">
                HEC Standard enforces Times New Roman 12pt, pure black text, justified paragraphs, 1.5 spacing, and centered tables &amp; figures.
              </p>
            </div>
            <Button variant="subtle" size="sm" onClick={applyHecPreset}>
              <CheckCircle2 className="h-3.5 w-3.5" />
              Apply HEC Rules
            </Button>
          </div>
          <div className="grid gap-2.5 sm:grid-cols-2">
            {TEMPLATE_CARDS.map((tpl) => {
              const selected = (cfg.template || "hec_standard") === tpl.id;
              return (
                <button
                  key={tpl.id}
                  type="button"
                  onClick={() => {
                    if (tpl.id === "hec_standard") applyHecPreset();
                    else set("template", tpl.id);
                  }}
                  className={`rounded-xl border p-3 text-left transition-colors cursor-pointer ${
                    selected
                      ? "border-accent bg-accent-soft/60"
                      : "border-line bg-white hover:bg-stone-50"
                  }`}
                >
                  <p className={`text-xs font-semibold ${selected ? "text-accent" : "text-ink"}`}>
                    {tpl.name}
                  </p>
                  <p className="mt-1 text-[11px] leading-snug text-ink-muted">{tpl.summary}</p>
                </button>
              );
            })}
          </div>

          {cfg.template === "custom" && (
            <Field
              label="Custom formatting instructions"
              htmlFor="custom-fmt"
              className="pt-2"
            >
              <Textarea
                id="custom-fmt"
                rows={2}
                placeholder="e.g. Left-aligned headings, 1-inch margins, APA 7th edition reference list"
                value={cfg.custom_instructions || ""}
                onChange={(e) => set("custom_instructions", e.target.value)}
              />
            </Field>
          )}
        </Card>

        {/* University Logo & Cover Page Details */}
        <Card className="p-5 space-y-4">
          <h2 className="text-sm font-semibold text-ink">
            University Logo, Submitted By &amp; Cover Page Details
          </h2>

          <div className="flex items-center gap-4 rounded-xl border border-line bg-stone-50/70 p-3">
            {logoUrl ? (
              <img
                src={logoUrl}
                alt="University logo"
                className="h-16 w-16 rounded-lg border border-line bg-white object-contain p-1 shrink-0"
              />
            ) : (
              <div className="flex h-16 w-16 shrink-0 items-center justify-center rounded-lg border border-dashed border-stone-300 bg-white text-ink-subtle">
                <ImagePlus className="h-5 w-5" />
              </div>
            )}
            <div className="min-w-0 flex-1 space-y-1.5">
              <p className="text-xs font-medium text-ink">University Logo (centered at top of cover page)</p>
              <div className="flex flex-wrap items-center gap-2">
                <input
                  ref={logoInputRef}
                  type="file"
                  accept=".png,.jpg,.jpeg"
                  onChange={(e) => handleLogoUpload(e.target.files)}
                  className="sr-only"
                />
                <Button variant="secondary" size="sm" onClick={() => logoInputRef.current?.click()}>
                  <ImagePlus className="h-3.5 w-3.5" />
                  {logoUrl ? "Change Logo" : "Upload Logo"}
                </Button>
                {logoUrl && (
                  <Button
                    variant="ghost"
                    size="sm"
                    className="text-red-600 hover:bg-red-50"
                    onClick={() =>
                      runAction("Removing university logo", () =>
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

          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="University / Institution name" htmlFor="ds-inst">
              <Input
                id="ds-inst"
                value={cfg.institution || ""}
                onChange={(e) => set("institution", e.target.value)}
                placeholder="e.g. COMSATS University Islamabad"
              />
            </Field>
            <Field label="Department / Faculty" htmlFor="ds-dept">
              <Input
                id="ds-dept"
                value={cfg.department || ""}
                onChange={(e) => set("department", e.target.value)}
                placeholder="e.g. Department of Computer Science"
              />
            </Field>
            <Field label="Assignment title (defaults to project title)" htmlFor="ds-title" className="sm:col-span-2">
              <Input
                id="ds-title"
                value={cfg.title || ""}
                onChange={(e) => set("title", e.target.value)}
                placeholder={project.title}
              />
            </Field>
            <Field label="Submitted By (Student Name)" htmlFor="ds-sname">
              <Input
                id="ds-sname"
                value={cfg.student_name || ""}
                onChange={(e) => set("student_name", e.target.value)}
              />
            </Field>
            <Field label="Roll No. / Registration No." htmlFor="ds-sid">
              <Input
                id="ds-sid"
                value={cfg.student_id || ""}
                onChange={(e) => set("student_id", e.target.value)}
              />
            </Field>
            <Field label="Section / Class" htmlFor="ds-section">
              <Input
                id="ds-section"
                value={cfg.section || ""}
                onChange={(e) => set("section", e.target.value)}
                placeholder="e.g. BSCS-5A"
              />
            </Field>
            <Field label="Semester" htmlFor="ds-semester">
              <Input
                id="ds-semester"
                value={cfg.semester || ""}
                onChange={(e) => set("semester", e.target.value)}
                placeholder="e.g. Fall 2026"
              />
            </Field>
            <Field label="Course code" htmlFor="ds-code">
              <Input
                id="ds-code"
                value={cfg.course_code || ""}
                onChange={(e) => set("course_code", e.target.value)}
                placeholder="e.g. CS-301"
              />
            </Field>
            <Field label="Course / Subject title" htmlFor="ds-course">
              <Input
                id="ds-course"
                value={cfg.course || ""}
                onChange={(e) => set("course", e.target.value)}
                placeholder={project.subject || "e.g. Computer Networks"}
              />
            </Field>
            <Field label="Submitted To (Instructor)" htmlFor="ds-instructor">
              <Input
                id="ds-instructor"
                value={cfg.instructor || ""}
                onChange={(e) => set("instructor", e.target.value)}
              />
            </Field>
            <Field label="Submission date" htmlFor="ds-date">
              <Input
                id="ds-date"
                value={cfg.date || ""}
                onChange={(e) => set("date", e.target.value)}
                placeholder="e.g. December 24, 2026"
              />
            </Field>
          </div>
        </Card>

        {/* HEC Typography, Alignment & Layout */}
        <Card className="p-5 space-y-4">
          <h2 className="text-sm font-semibold text-ink">Formatting &amp; HEC Layout Rules</h2>
          <div className="grid gap-4 sm:grid-cols-3">
            <Field label="Font family" htmlFor="ds-font">
              <Select
                id="ds-font"
                value={cfg.font || "Times New Roman"}
                onChange={(e) => set("font", e.target.value)}
              >
                {["Times New Roman", "Georgia", "Cambria", "Calibri", "Arial"].map((f) => (
                  <option key={f} value={f}>
                    {f}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Body alignment" htmlFor="ds-align">
              <Select
                id="ds-align"
                value={cfg.alignment || "justify"}
                onChange={(e) => set("alignment", e.target.value as DocSettings["alignment"])}
              >
                <option value="justify">Justified (HEC Standard)</option>
                <option value="left">Left Aligned</option>
              </Select>
            </Field>
            <Field label="Text color" htmlFor="ds-color">
              <Select
                id="ds-color"
                value={cfg.text_color || "black"}
                onChange={(e) => set("text_color", e.target.value as DocSettings["text_color"])}
              >
                <option value="black">Pure Black (#000000 · HEC)</option>
                <option value="navy">Dark Slate / Navy Headings</option>
              </Select>
            </Field>
          </div>

          <div className="grid gap-4 sm:grid-cols-3">
            <Field label="Heading style" htmlFor="ds-hstyle">
              <Select
                id="ds-hstyle"
                value={cfg.heading_style || "hec"}
                onChange={(e) =>
                  set("heading_style", e.target.value as DocSettings["heading_style"])
                }
              >
                <option value="hec">HEC (14pt H1 · 13pt H2 · Black)</option>
                <option value="classic">Classic Academic</option>
                <option value="modern">Modern Accent Rule</option>
                <option value="numbered">Numbered Sections</option>
              </Select>
            </Field>
            <Field label="Citation style" htmlFor="ds-cite">
              <Select
                id="ds-cite"
                value={cfg.citation_style || "APA"}
                onChange={(e) => set("citation_style", e.target.value)}
              >
                {["APA", "Harvard", "MLA", "IEEE", "Chicago", "None"].map((st) => (
                  <option key={st} value={st}>
                    {st}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Font size (pt)" htmlFor="ds-fs">
              <Input
                id="ds-fs"
                type="number"
                min={9}
                max={16}
                step={0.5}
                value={cfg.font_size ?? 12}
                onChange={(e) => set("font_size", Number(e.target.value) || 12)}
              />
            </Field>
          </div>

          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Line spacing" htmlFor="ds-ls">
              <Input
                id="ds-ls"
                type="number"
                min={1}
                max={2.5}
                step={0.15}
                value={cfg.line_spacing ?? 1.5}
                onChange={(e) => set("line_spacing", Number(e.target.value) || 1.5)}
              />
            </Field>
            <Field label="Margins (cm — 2.54 cm = 1 inch)" htmlFor="ds-mg">
              <Input
                id="ds-mg"
                type="number"
                min={1}
                max={4}
                step={0.1}
                value={cfg.margin_cm ?? 2.54}
                onChange={(e) => set("margin_cm", Number(e.target.value) || 2.54)}
              />
            </Field>
          </div>

          <div className="grid gap-3 sm:grid-cols-2 pt-1">
            <CheckboxField
              checked={cfg.center_tables !== false}
              onChange={(v) => set("center_tables", v)}
              label="Center tables & table cells (HEC)"
            />
            <CheckboxField
              checked={cfg.center_images !== false}
              onChange={(v) => set("center_images", v)}
              label="Center images & figure captions (HEC)"
            />
            <CheckboxField
              checked={cfg.cover_page !== false}
              onChange={(v) => set("cover_page", v)}
              label="Include cover page"
            />
            <CheckboxField
              checked={Boolean(cfg.toc)}
              onChange={(v) => set("toc", v)}
              label="Include table of contents"
            />
            <CheckboxField
              checked={cfg.page_numbers !== false}
              onChange={(v) => set("page_numbers", v)}
              label="Show page numbering"
            />
          </div>
        </Card>

        {/* References / Bibliography */}
        <Card className="p-5 space-y-3">
          <Field
            label="References / Bibliography (one verified source per line)"
            htmlFor="ds-refs"
            hint="Only include real, verified books, papers, or course materials. Hanging indentation is applied automatically in DOCX."
          >
            <Textarea
              id="ds-refs"
              rows={5}
              placeholder="Tanenbaum, A. S., Feamster, N., & Wetherall, D. J. (2021). Computer Networks (6th ed.). Pearson."
              value={cfg.references || ""}
              onChange={(e) => set("references", e.target.value)}
            />
          </Field>

          <div className="flex justify-end gap-2 pt-2">
            <Button variant="secondary" onClick={() => handleSave(false)}>
              <Save className="h-4 w-4" />
              Save Settings
            </Button>
            <Button onClick={() => handleSave(true)}>
              Save &amp; Continue to Export
              <ArrowRight className="h-4 w-4" />
            </Button>
          </div>
        </Card>
      </div>

      {/* Right: Live Cover Preview */}
      <div className="lg:col-span-5 space-y-3">
        <div className="sticky top-6 space-y-2">
          <div className="flex items-center justify-between">
            <h2 className="text-xs font-semibold uppercase tracking-wide text-ink-muted">
              Live Cover Preview
            </h2>
            <span className="font-mono text-[11px] text-ink-subtle">
              {cfg.font || "Times New Roman"} · {cfg.font_size ?? 12}pt ·{" "}
              {(cfg.alignment || "justify") === "justify" ? "Justified" : "Left"}
            </span>
          </div>
          {cfg.cover_page === false ? (
            <Card className="p-8 text-center text-xs text-ink-muted">
              Cover page is turned off. A compact header with your logo and details will appear at the top of page 1.
            </Card>
          ) : (
            <DocumentPreview
              project={project}
              settings={cfg}
              sections={project.sections}
              compact
            />
          )}
        </div>
      </div>
    </div>
  );
}
