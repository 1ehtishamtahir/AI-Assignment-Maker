"use client";

import React, { useEffect, useRef, useState } from "react";
import {
  CheckCircle2,
  Eye,
  EyeOff,
  ImagePlus,
  Loader2,
  PlugZap,
  RefreshCw,
  Save,
  ShieldCheck,
  XCircle,
} from "lucide-react";
import { API_BASE, api } from "@/lib/api";
import type { UserSettings } from "@/lib/types";
import { TEMPLATE_CARDS } from "@/lib/utils";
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

const DEFAULT_SETTINGS: UserSettings = {
  ai_provider: "mock",
  ai_model: "",
  local_endpoint: "",
  has_api_key: false,
  default_template: "hec_standard",
  default_humanize: false,
  default_student_details: {
    institution: "",
    department: "",
    student_name: "",
    student_id: "",
    section: "",
    semester: "",
    course_code: "",
    course: "",
    instructor: "",
    logo_filename: "",
  },
  formatting_preferences: {
    font: "Times New Roman",
    font_size: 12,
    heading_style: "hec",
    alignment: "justify",
    text_color: "black",
    line_spacing: 1.5,
    margin_cm: 2.54,
    center_tables: true,
    center_images: true,
    page_numbers: true,
    cover_page: true,
    toc: false,
    citation_style: "APA",
    custom_instructions: "",
  },
};

const GEMINI_PRESETS = [
  { id: "gemini-2.5-flash", label: "Gemini 2.5 Flash (Recommended — Fast & Multimodal)" },
  { id: "gemini-2.5-pro", label: "Gemini 2.5 Pro (Deep Reasoning)" },
  { id: "gemini-2.5-flash-lite", label: "Gemini 2.5 Flash-Lite (Ultra Fast)" },
  { id: "gemini-3-flash-preview", label: "Gemini 3 Flash Preview (Latest Preview)" },
  { id: "gemini-3.1-pro-preview", label: "Gemini 3.1 Pro Preview (Latest Pro Preview)" },
];

export default function SettingsPage() {
  const [settings, setSettings] = useState<UserSettings>(DEFAULT_SETTINGS);
  const [apiKeyInput, setApiKeyInput] = useState("");
  const [showKey, setShowKey] = useState(false);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [fetchingModels, setFetchingModels] = useState(false);
  const [geminiModels, setGeminiModels] = useState(GEMINI_PRESETS);
  const [saveMsg, setSaveMsg] = useState("");
  const [testResult, setTestResult] = useState<{ ok: boolean; message: string } | null>(null);
  const [error, setError] = useState("");
  const logoRef = useRef<HTMLInputElement>(null);

  const handleFetchGeminiModels = async () => {
    setFetchingModels(true);
    setError("");
    setSaveMsg("");
    try {
      const res = await api<{ models: Array<{ id: string; label: string }>; default: string }>(
        "/api/settings/models",
        { method: "POST", json: { api_key: apiKeyInput } }
      );
      if (res.models?.length) {
        setGeminiModels(res.models);
        if (!settings.ai_model) {
          setSettings((s) => ({ ...s, ai_model: res.models[0].id }));
        }
        setSaveMsg(`Loaded ${res.models.length} live Gemini model(s) from Google AI.`);
      }
    } catch (err: any) {
      setError(err.message);
    } finally {
      setFetchingModels(false);
    }
  };

  const handleDefaultLogoUpload = async (files: FileList | null) => {
    const file = files?.[0];
    if (!file) return;
    setSaving(true);
    setError("");
    try {
      const fd = new FormData();
      fd.append("file", file);
      const res = await api<{ settings: UserSettings }>("/api/settings/logo", {
        method: "POST",
        body: fd,
      });
      setSettings(res.settings);
      setSaveMsg("Default university logo updated.");
    } catch (err: any) {
      setError(err.message);
    } finally {
      setSaving(false);
      if (logoRef.current) logoRef.current.value = "";
    }
  };

  const handleDefaultLogoRemove = async () => {
    setSaving(true);
    try {
      const res = await api<UserSettings>("/api/settings/logo", { method: "DELETE" });
      setSettings(res);
      setSaveMsg("Default university logo removed.");
    } catch (err: any) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  };

  useEffect(() => {
    api<UserSettings>("/api/settings")
      .then(setSettings)
      .catch((e) => setError(e.message));
  }, []);

  const updateStudent = (key: string, val: string) => {
    setSettings((s) => ({
      ...s,
      default_student_details: { ...s.default_student_details, [key]: val },
    }));
  };

  const updateFmt = (key: string, val: any) => {
    setSettings((s) => ({
      ...s,
      formatting_preferences: { ...s.formatting_preferences, [key]: val },
    }));
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setSaveMsg("");
    setError("");
    try {
      const updated = await api<UserSettings>("/api/settings", {
        method: "PUT",
        json: {
          ai_provider: settings.ai_provider,
          ai_model: settings.ai_model,
          local_endpoint: settings.local_endpoint,
          api_key: apiKeyInput,
          default_template: settings.default_template,
          default_humanize: settings.default_humanize,
          default_student_details: settings.default_student_details,
          formatting_preferences: settings.formatting_preferences,
        },
      });
      setSettings(updated);
      setApiKeyInput("");
      setSaveMsg("Settings saved.");
    } catch (err: any) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  };

  const handleClearKey = async () => {
    setSaving(true);
    try {
      const updated = await api<UserSettings>("/api/settings", {
        method: "PUT",
        json: { api_key: "__CLEAR__" },
      });
      setSettings(updated);
      setSaveMsg("Stored API key removed.");
    } catch (err: any) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  };

  const handleTestConnection = async () => {
    setTesting(true);
    setTestResult(null);
    setError("");
    try {
      // Save current provider settings first if unsaved key was typed
      if (apiKeyInput) {
        const updated = await api<UserSettings>("/api/settings", {
          method: "PUT",
          json: {
            ai_provider: settings.ai_provider,
            ai_model: settings.ai_model,
            local_endpoint: settings.local_endpoint,
            api_key: apiKeyInput,
          },
        });
        setSettings(updated);
        setApiKeyInput("");
      } else {
        await api("/api/settings", {
          method: "PUT",
          json: {
            ai_provider: settings.ai_provider,
            ai_model: settings.ai_model,
            local_endpoint: settings.local_endpoint,
          },
        });
      }
      const res = await api<{ ok: boolean; message: string }>("/api/settings/test-connection", {
        method: "POST",
      });
      setTestResult(res);
    } catch (err: any) {
      setTestResult({ ok: false, message: err.message });
    } finally {
      setTesting(false);
    }
  };

  return (
    <div className="mx-auto max-w-3xl px-6 py-8 lg:px-10">
      <header className="mb-6">
        <h1 className="text-2xl font-semibold tracking-tight text-ink">Settings</h1>
        <p className="mt-1 text-sm text-ink-muted">
          Configure your AI provider, default student details, and preferred document formatting template.
        </p>
      </header>

      <form onSubmit={handleSave} className="space-y-6">
        {/* AI Provider Configuration */}
        <Card className="p-5 space-y-4">
          <div className="flex items-center justify-between">
            <div>
              <h2 className="text-sm font-semibold text-ink">AI Provider &amp; Model</h2>
              <p className="mt-0.5 text-xs text-ink-muted">
                Provider integration sits behind a common adapter — switch between OpenAI, Gemini, or local models anytime.
              </p>
            </div>
            <Badge tone={settings.ai_provider === "mock" ? "warn" : "success"}>
              {settings.ai_provider === "mock" ? "Offline Mock" : settings.ai_provider.toUpperCase()}
            </Badge>
          </div>

          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Provider" htmlFor="ai-provider">
              <Select
                id="ai-provider"
                value={settings.ai_provider}
                onChange={(e) => {
                  const nextProv = e.target.value as UserSettings["ai_provider"];
                  setSettings((s) => ({
                    ...s,
                    ai_provider: nextProv,
                    ai_model:
                      nextProv === "gemini" && !s.ai_model
                        ? "gemini-2.5-flash"
                        : s.ai_model,
                  }));
                }}
              >
                <option value="gemini">Google Gemini (Recommended — Multimodal PDF &amp; Image)</option>
                <option value="openai">OpenAI (ChatGPT API)</option>
                <option value="local">Local Model (Ollama / LM Studio / OpenAI-compatible)</option>
                <option value="mock">Mock (Offline testing — no API key needed)</option>
              </Select>
            </Field>

            {settings.ai_provider === "gemini" ? (
              <Field
                label="Gemini model"
                htmlFor="ai-model-select"
                hint="Pick a latest Gemini model or click Fetch Live Models to list every model enabled on your key."
              >
                <div className="space-y-2">
                  <div className="flex gap-1.5">
                    <Select
                      id="ai-model-select"
                      value={
                        geminiModels.some((m) => m.id === (settings.ai_model || "gemini-2.5-flash"))
                          ? settings.ai_model || "gemini-2.5-flash"
                          : "__custom__"
                      }
                      onChange={(e) => {
                        if (e.target.value !== "__custom__") {
                          setSettings({ ...settings, ai_model: e.target.value });
                        }
                      }}
                    >
                      {geminiModels.map((m) => (
                        <option key={m.id} value={m.id}>
                          {m.label}
                        </option>
                      ))}
                      <option value="__custom__">Custom model ID…</option>
                    </Select>
                    <Button
                      variant="secondary"
                      size="sm"
                      title="Fetch live available models from Google Gemini API"
                      onClick={handleFetchGeminiModels}
                      disabled={fetchingModels}
                      className="h-9 shrink-0"
                    >
                      {fetchingModels ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <RefreshCw className="h-3.5 w-3.5" />
                      )}
                      Fetch Live
                    </Button>
                  </div>
                  <Input
                    id="ai-model"
                    aria-label="Custom Gemini model ID"
                    value={settings.ai_model}
                    onChange={(e) => setSettings({ ...settings, ai_model: e.target.value })}
                    placeholder="gemini-2.5-flash"
                    autoCorrect="off"
                    autoCapitalize="none"
                    spellCheck={false}
                    className="h-8 font-mono text-xs"
                  />
                </div>
              </Field>
            ) : (
              <Field
                label="Model name"
                htmlFor="ai-model"
                hint={
                  settings.ai_provider === "openai"
                    ? "Default: gpt-4o-mini"
                    : settings.ai_provider === "local"
                    ? "e.g. llama3, qwen2.5, mistral"
                    : "Unused in mock mode"
                }
              >
                <Input
                  id="ai-model"
                  value={settings.ai_model}
                  onChange={(e) => setSettings({ ...settings, ai_model: e.target.value })}
                  placeholder={settings.ai_provider === "local" ? "llama3" : "gpt-4o-mini"}
                  autoCorrect="off"
                  autoCapitalize="none"
                  spellCheck={false}
                />
              </Field>
            )}
          </div>

          {(settings.ai_provider === "local" || settings.ai_provider === "openai") && (
            <Field
              label={settings.ai_provider === "local" ? "Local model endpoint" : "Custom API base URL (optional)"}
              htmlFor="local-endpoint"
              hint="Example: http://localhost:11434/v1 for Ollama or http://localhost:1234/v1 for LM Studio."
            >
              <Input
                id="local-endpoint"
                type="url"
                value={settings.local_endpoint}
                onChange={(e) => setSettings({ ...settings, local_endpoint: e.target.value })}
                placeholder={settings.ai_provider === "local" ? "http://localhost:11434/v1" : "https://api.openai.com/v1"}
                autoCorrect="off"
                autoCapitalize="none"
                spellCheck={false}
              />
            </Field>
          )}

          {settings.ai_provider !== "mock" && (
            <Field
              label="API Key"
              htmlFor="api-key"
              hint={
                settings.has_api_key
                  ? "An API key is stored securely on the backend. Leave blank to keep it, or type a new one to replace it."
                  : "Stored locally in the backend SQLite database and never returned to the browser."
              }
            >
              <div className="flex gap-2">
                <div className="relative flex-1">
                  <Input
                    id="api-key"
                    type={showKey ? "text" : "password"}
                    autoComplete="new-password"
                    value={apiKeyInput}
                    onChange={(e) => setApiKeyInput(e.target.value)}
                    placeholder={settings.has_api_key ? "•••••••••••••••• (saved)" : "Enter provider API key"}
                    className="pr-10"
                  />
                  <button
                    type="button"
                    aria-pressed={showKey}
                    aria-label={showKey ? "Hide API key" : "Show API key"}
                    onClick={() => setShowKey((v) => !v)}
                    className="absolute right-2.5 top-2 text-ink-subtle hover:text-ink"
                  >
                    {showKey ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                  </button>
                </div>
                {settings.has_api_key && (
                  <Button variant="secondary" onClick={handleClearKey} disabled={saving}>
                    Remove Key
                  </Button>
                )}
              </div>
            </Field>
          )}

          <div className="rounded-lg border border-line bg-stone-50/70 p-3.5">
            <CheckboxField
              checked={settings.default_humanize}
              onChange={(checked) => setSettings({ ...settings, default_humanize: checked })}
              label="Enable Humanize by default on new assignments"
              description="Runs a second editorial pass powered by the blader/humanizer skill to remove AI-sounding phrasing while keeping facts and citations intact."
            />
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
            <p className="flex items-center gap-1.5 text-xs text-ink-subtle">
              <ShieldCheck className="h-3.5 w-3.5 text-emerald-600" />
              API keys never leave the local backend.
            </p>
            <Button variant="secondary" size="sm" onClick={handleTestConnection} disabled={testing}>
              {testing ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <PlugZap className="h-3.5 w-3.5" />}
              Test Connection
            </Button>
          </div>

          {testResult && (
            <div
              role="status"
              aria-live="polite"
              className={`flex items-start gap-2 rounded-lg border px-3 py-2.5 text-xs ${
                testResult.ok
                  ? "border-emerald-200 bg-emerald-50 text-emerald-900"
                  : "border-red-200 bg-red-50 text-red-800"
              }`}
            >
              {testResult.ok ? (
                <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-600" />
              ) : (
                <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-red-600" />
              )}
              <span>{testResult.message}</span>
            </div>
          )}
        </Card>

        {/* Default Student Details & University Logo */}
        <Card className="p-5 space-y-4">
          <div>
            <h2 className="text-sm font-semibold text-ink">Default University Logo &amp; Student Details</h2>
            <p className="mt-0.5 text-xs text-ink-muted">
              Pre-filled automatically on new assignment cover pages (Submitted By, Section, University Name, and Logo).
            </p>
          </div>

          <div className="flex items-center gap-4 rounded-xl border border-line bg-stone-50/70 p-3">
            {settings.default_student_details.logo_filename ? (
              <img
                src={`${API_BASE}/api/assets/${encodeURIComponent(settings.default_student_details.logo_filename)}`}
                alt="Default university logo"
                className="h-14 w-14 rounded-lg border border-line bg-white object-contain p-1 shrink-0"
              />
            ) : (
              <div className="flex h-14 w-14 shrink-0 items-center justify-center rounded-lg border border-dashed border-stone-300 bg-white text-ink-subtle">
                <ImagePlus className="h-5 w-5" />
              </div>
            )}
            <div className="min-w-0 flex-1 space-y-1.5">
              <p className="text-xs font-medium text-ink">Default University Logo</p>
              <div className="flex flex-wrap items-center gap-2">
                <input
                  ref={logoRef}
                  type="file"
                  accept=".png,.jpg,.jpeg"
                  onChange={(e) => handleDefaultLogoUpload(e.target.files)}
                  className="sr-only"
                />
                <Button variant="secondary" size="sm" onClick={() => logoRef.current?.click()} disabled={saving}>
                  <ImagePlus className="h-3.5 w-3.5" />
                  {settings.default_student_details.logo_filename ? "Change Logo" : "Upload Logo"}
                </Button>
                {settings.default_student_details.logo_filename && (
                  <Button variant="ghost" size="sm" className="text-red-600" onClick={handleDefaultLogoRemove} disabled={saving}>
                    Remove
                  </Button>
                )}
              </div>
            </div>
          </div>

          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="University / Institution" htmlFor="st-inst">
              <Input
                id="st-inst"
                value={settings.default_student_details.institution}
                onChange={(e) => updateStudent("institution", e.target.value)}
                placeholder="e.g. University of Engineering & Technology"
              />
            </Field>
            <Field label="Department / Faculty" htmlFor="st-dept">
              <Input
                id="st-dept"
                value={settings.default_student_details.department || ""}
                onChange={(e) => updateStudent("department", e.target.value)}
                placeholder="e.g. Department of Computer Science"
              />
            </Field>
            <Field label="Submitted By (Student full name)" htmlFor="st-name">
              <Input
                id="st-name"
                autoComplete="name"
                value={settings.default_student_details.student_name}
                onChange={(e) => updateStudent("student_name", e.target.value)}
              />
            </Field>
            <Field label="Roll No. / Registration No." htmlFor="st-id">
              <Input
                id="st-id"
                value={settings.default_student_details.student_id}
                onChange={(e) => updateStudent("student_id", e.target.value)}
              />
            </Field>
            <Field label="Default section / class" htmlFor="st-section">
              <Input
                id="st-section"
                value={settings.default_student_details.section || ""}
                onChange={(e) => updateStudent("section", e.target.value)}
                placeholder="e.g. BSCS-5A"
              />
            </Field>
            <Field label="Default semester" htmlFor="st-sem">
              <Input
                id="st-sem"
                value={settings.default_student_details.semester || ""}
                onChange={(e) => updateStudent("semester", e.target.value)}
                placeholder="e.g. Fall 2026"
              />
            </Field>
            <Field label="Default course / subject" htmlFor="st-course">
              <Input
                id="st-course"
                value={settings.default_student_details.course}
                onChange={(e) => updateStudent("course", e.target.value)}
              />
            </Field>
            <Field label="Default Submitted To (Instructor)" htmlFor="st-inst-name">
              <Input
                id="st-inst-name"
                value={settings.default_student_details.instructor}
                onChange={(e) => updateStudent("instructor", e.target.value)}
              />
            </Field>
          </div>
        </Card>

        {/* Default Document Template & Formatting */}
        <Card className="p-5 space-y-4">
          <div>
            <h2 className="text-sm font-semibold text-ink">Default Document Template &amp; Formatting</h2>
            <p className="mt-0.5 text-xs text-ink-muted">
              Applied as the starting configuration for every new assignment.
            </p>
          </div>

          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Default template" htmlFor="def-tpl">
              <Select
                id="def-tpl"
                value={settings.default_template}
                onChange={(e) =>
                  setSettings({
                    ...settings,
                    default_template: e.target.value as UserSettings["default_template"],
                  })
                }
              >
                {TEMPLATE_CARDS.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.name}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Default citation style" htmlFor="def-cite">
              <Select
                id="def-cite"
                value={settings.formatting_preferences.citation_style}
                onChange={(e) => updateFmt("citation_style", e.target.value)}
              >
                {["APA", "Harvard", "MLA", "IEEE", "Chicago", "None"].map((st) => (
                  <option key={st} value={st}>
                    {st}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Font family" htmlFor="def-font">
              <Select
                id="def-font"
                value={settings.formatting_preferences.font}
                onChange={(e) => updateFmt("font", e.target.value)}
              >
                {["Times New Roman", "Georgia", "Cambria", "Calibri", "Arial"].map((f) => (
                  <option key={f} value={f}>
                    {f}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Heading style" htmlFor="def-hstyle">
              <Select
                id="def-hstyle"
                value={settings.formatting_preferences.heading_style}
                onChange={(e) => updateFmt("heading_style", e.target.value)}
              >
                <option value="hec">HEC (14pt H1 · 13pt H2 · Black)</option>
                <option value="classic">Classic Academic</option>
                <option value="modern">Modern Accent Rule</option>
                <option value="numbered">Numbered Sections</option>
              </Select>
            </Field>
          </div>

          <div className="grid gap-4 sm:grid-cols-3">
            <Field label="Font size (pt)" htmlFor="def-fs">
              <Input
                id="def-fs"
                type="number"
                min={9}
                max={16}
                step={0.5}
                value={settings.formatting_preferences.font_size}
                onChange={(e) => updateFmt("font_size", Number(e.target.value) || 12)}
              />
            </Field>
            <Field label="Line spacing" htmlFor="def-ls">
              <Input
                id="def-ls"
                type="number"
                min={1}
                max={2.5}
                step={0.15}
                value={settings.formatting_preferences.line_spacing}
                onChange={(e) => updateFmt("line_spacing", Number(e.target.value) || 1.5)}
              />
            </Field>
            <Field label="Margins (cm)" htmlFor="def-mg">
              <Input
                id="def-mg"
                type="number"
                min={1}
                max={4}
                step={0.1}
                value={settings.formatting_preferences.margin_cm}
                onChange={(e) => updateFmt("margin_cm", Number(e.target.value) || 2.54)}
              />
            </Field>
          </div>

          <div className="flex flex-wrap gap-6 pt-1">
            <CheckboxField
              checked={settings.formatting_preferences.cover_page}
              onChange={(v) => updateFmt("cover_page", v)}
              label="Include cover page"
            />
            <CheckboxField
              checked={settings.formatting_preferences.toc}
              onChange={(v) => updateFmt("toc", v)}
              label="Include table of contents"
            />
            <CheckboxField
              checked={settings.formatting_preferences.page_numbers}
              onChange={(v) => updateFmt("page_numbers", v)}
              label="Show page numbers"
            />
          </div>
        </Card>

        {error && (
          <div role="alert" className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">
            {error}
          </div>
        )}

        <div className="flex items-center justify-between">
          <div role="status" aria-live="polite" className="text-sm text-emerald-700 font-medium">
            {saveMsg}
          </div>
          <Button type="submit" size="lg" disabled={saving}>
            {saving ? <Loader2 className="h-4 w-4 animate-spin" /> : <Save className="h-4 w-4" />}
            Save Settings
          </Button>
        </div>
      </form>
    </div>
  );
}
