import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB"];
  const idx = Math.min(units.length - 1, Math.floor(Math.log(bytes) / Math.log(1024)));
  const val = bytes / Math.pow(1024, idx);
  return `${val < 10 && idx > 0 ? val.toFixed(1) : Math.round(val)} ${units[idx]}`;
}

export function formatDate(iso?: string): string {
  if (!iso) return "—";
  try {
    const d = new Date(iso);
    return new Intl.DateTimeFormat("en-US", {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    }).format(d);
  } catch {
    return iso.slice(0, 16).replace("T", " ");
  }
}

export const STATUS_META: Record<string, { label: string; tone: "neutral" | "info" | "warn" | "success" | "danger" }> = {
  draft: { label: "Draft", tone: "neutral" },
  extracted: { label: "Extracted", tone: "info" },
  analyzed: { label: "Analyzed", tone: "info" },
  confirmed: { label: "Brief Confirmed", tone: "info" },
  generated: { label: "Draft Ready", tone: "success" },
  exported: { label: "Exported", tone: "success" },
};

export const TEMPLATE_CARDS = [
  {
    id: "hec_standard",
    name: "HEC Standard",
    summary: "Times New Roman 12pt, pure black text, justified body, 1.5 spacing, centered logo, tables & figures.",
    font: "Times New Roman 12pt",
    spacing: "Justified · 1.5x",
  },
  {
    id: "clean_academic",
    name: "Clean Academic",
    summary: "Modern cover page with subtle divider, crisp heading hierarchy, and page footers.",
    font: "Georgia / Times",
    spacing: "1.5x spacing",
  },
  {
    id: "simple_university",
    name: "Simple University",
    summary: "Traditional university submission format with centered logo and structured details table.",
    font: "Times New Roman 12pt",
    spacing: "1.5x–2.0x spacing",
  },
  {
    id: "custom",
    name: "Custom Format",
    summary: "Follow your course rubric with custom margins, heading styles, fonts, and alignment.",
    font: "Configurable",
    spacing: "Configurable",
  },
] as const;
