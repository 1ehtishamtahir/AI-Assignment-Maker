"use client";

import React from "react";
import { API_BASE } from "@/lib/api";
import type { AssignmentProject, AssignmentSection, DocSettings } from "@/lib/types";

interface Block {
  kind: "h2" | "h3" | "code" | "ul" | "ol" | "table" | "img" | "p";
  value: any;
}

const IMG_RE = /^!\[([^\]]*)\]\((?:asset:\/\/|\/api\/assets\/)?([^)\s]+)\)\s*$/;
const HR_RE = /^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/;

function cleanDisplayMath(text: string): string {
  const subs: Array<[RegExp, string]> = [
    [/\\text\{([^}]*)\}/g, "$1"],
    [/\\mathrm\{([^}]*)\}/g, "$1"],
    [/\\mathbf\{([^}]*)\}/g, "$1"],
    [/\\rightarrow|\\to\b/g, "→"],
    [/\\leftarrow/g, "←"],
    [/\\implies|\\Rightarrow/g, "⇒"],
    [/\\leq|\\le\b/g, "≤"],
    [/\\geq|\\ge\b/g, "≥"],
    [/\\neq|\\ne\b/g, "≠"],
    [/\\approx/g, "≈"],
    [/\\times/g, "×"],
    [/\\cdot/g, "·"],
    [/\\pm/g, "±"],
  ];
  const cleanInner = (_: string, inner: string) => {
    let out = inner;
    for (const [re, rep] of subs) out = out.replace(re, rep);
    return out.trim();
  };
  // Defensively ensure triple-backtick fences always sit on their own lines before splitting
  const normalized = (text || "")
    .replace(/\r\n/g, "\n")
    .replace(/([^\n`])(```[a-zA-Z0-9_-]*)/g, "$1\n$2");
  // Split out fenced code blocks so SQL/Kotlin/XML/Python code is preserved verbatim!
  const fenceParts = normalized.split(/(```[^\n]*\n[\s\S]*?```)/g);
  return fenceParts
    .map((part, idx) => {
      if (idx % 2 === 1) return "\n" + part + "\n";
      let s = part.replace(/\$\$([\s\S]+?)\$\$/g, cleanInner);
      s = s.replace(/(?<!\\)\$(?!\d+(?:\.\d+)?\b\s*(?:to|and|or|,|\.|million|billion|k\b))([^$\n]+?)\$/g, cleanInner);
      for (const [re, rep] of subs) s = s.replace(re, rep);
      return s
        .split(/\n/)
        .map((ln) => {
          const isSep =
            ln.includes("|") &&
            ln
              .trim()
              .replace(/^\||\|$/g, "")
              .split("|")
              .every((c) => /^:?-{2,}:?$/.test(c.trim()));
          if (isSep) return ln;
          return ln
            .split(/(`[^`\n]+`)/g)
            .map((seg, si) =>
              si % 2 === 1
                ? seg
                : seg
                    .replace(/\s*<->\s*/g, " ↔ ")
                    .replace(/\s*<=>\s*/g, " ⇔ ")
                    .replace(/(?<!-)\s*->\s*/g, " → ")
                    .replace(/\s*=>\s*/g, " ⇒ ")
                    .replace(/\s*<=\s*/g, " ≤ ")
                    .replace(/\s*>=\s*/g, " ≥ ")
                    .replace(/\s*!=\s*/g, " ≠ ")
                    .replace(/\s*\+\/-\s*/g, " ± ")
            )
            .join("");
        })
        .join("\n");
    })
    .join("");
}

export function parseMarkdownBlocks(text: string): Block[] {
  const lines = cleanDisplayMath(text || "").split(/\r?\n/);
  const out: Block[] = [];
  let i = 0;

  while (i < lines.length) {
    const ln = lines[i].trimEnd();
    if (!ln.trim() || HR_RE.test(ln)) {
      i += 1;
    } else if (ln.trim().startsWith("```")) {
      const lang = ln.trim().slice(3).trim();
      const codeLines: string[] = [];
      i += 1;
      while (i < lines.length && !lines[i].trim().startsWith("```")) {
        codeLines.push(lines[i]);
        i += 1;
      }
      if (i < lines.length && lines[i].trim().startsWith("```")) i += 1;
      out.push({ kind: "code", value: { lang, code: codeLines.join("\n") } });
    } else if (IMG_RE.test(ln.trim())) {
      const m = ln.trim().match(IMG_RE)!;
      out.push({ kind: "img", value: { caption: m[1].trim(), filename: m[2].trim() } });
      i += 1;
    } else if (ln.startsWith("### ")) {
      out.push({ kind: "h3", value: ln.slice(4).trim() });
      i += 1;
    } else if (ln.startsWith("## ")) {
      out.push({ kind: "h2", value: ln.slice(3).trim() });
      i += 1;
    } else if (/^\s*[-*•]\s+/.test(ln)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*[-*•]\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*[-*•]\s+/, "").trim());
        i += 1;
      }
      out.push({ kind: "ul", value: items });
    } else if (/^\s*\d+[.)]\s+/.test(ln)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*\d+[.)]\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*\d+[.)]\s+/, "").trim());
        i += 1;
      }
      out.push({ kind: "ol", value: items });
    } else if (
      ln.includes("|") &&
      ((ln.match(/\|/g) || []).length >= 2 ||
        (i + 1 < lines.length && /^\s*\|?\s*:?-{2,}:?\s*\|?\s*$/.test(lines[i + 1])))
    ) {
      const rows: string[][] = [];
      while (i < lines.length && lines[i].includes("|")) {
        const cells = lines[i].trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
        if (!cells.every((c) => /^:?-{2,}:?$/.test(c))) {
          rows.push(cells);
        }
        i += 1;
      }
      if (rows.length) out.push({ kind: "table", value: rows });
    } else {
      const para: string[] = [ln.trim()];
      i += 1;
      while (
        i < lines.length &&
        lines[i].trim() &&
        !lines[i].trim().startsWith("```") &&
        !HR_RE.test(lines[i]) &&
        !IMG_RE.test(lines[i].trim()) &&
        !/^(#{2,3}\s|\s*[-*•]\s|\s*\d+[.)]\s)/.test(lines[i]) &&
        !(lines[i].includes("|") && (lines[i].match(/\|/g) || []).length >= 2)
      ) {
        para.push(lines[i].trim());
        i += 1;
      }
      out.push({ kind: "p", value: para.join(" ") });
    }
  }
  return out;
}

function InlineCodeAware({ text }: { text: string }) {
  const subs = text.split(/(`[^`\n]+`)/g);
  return (
    <>
      {subs.map((sub, i) =>
        sub.startsWith("`") && sub.endsWith("`") && sub.length > 2 ? (
          <code key={i} className="rounded bg-stone-100 px-1 py-0.5 font-mono text-[0.88em] text-black">
            {sub.slice(1, -1)}
          </code>
        ) : (
          <React.Fragment key={i}>{sub}</React.Fragment>
        )
      )}
    </>
  );
}

function InlineText({ text, pureBlack }: { text: string; pureBlack?: boolean }) {
  // Support `inline code`, **A* Search** bold (including nested `code` inside **...**), and never treat A* as italic!
  const parts = text.split(
    /(`[^`\n]+`|\*\*(?!\s)(?:(?!\*\*).)+?(?<!\s)\*\*|(?<!\w)\*(?!\s)[^*\n]+?(?<!\s)\*(?!\w))/g
  );
  return (
    <>
      {parts.map((part, idx) => {
        if (!part) return null;
        if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
          return (
            <code
              key={idx}
              className="rounded bg-stone-100 px-1 py-0.5 font-mono text-[0.88em] text-black"
            >
              {part.slice(1, -1)}
            </code>
          );
        }
        if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
          return (
            <strong key={idx} className={`font-semibold ${pureBlack ? "text-black" : "text-ink"}`}>
              <InlineCodeAware text={part.slice(2, -2)} />
            </strong>
          );
        }
        if (part.startsWith("*") && part.endsWith("*") && part.length > 2) {
          return (
            <em key={idx}>
              <InlineCodeAware text={part.slice(1, -1)} />
            </em>
          );
        }
        return <React.Fragment key={idx}>{part}</React.Fragment>;
      })}
    </>
  );
}

export function RenderedMarkdown({
  text,
  fontClass,
  justify = true,
  pureBlack = true,
  centerTables = true,
  centerImages = true,
}: {
  text: string;
  fontClass?: string;
  justify?: boolean;
  pureBlack?: boolean;
  centerTables?: boolean;
  centerImages?: boolean;
}) {
  const blocks = parseMarkdownBlocks(text);
  if (!blocks.length) {
    return <p className="italic text-ink-subtle text-sm">No content written in this section yet.</p>;
  }

  let figCounter = 0;
  const textColorClass = pureBlack ? "text-black" : "text-stone-800";
  const alignClass = justify ? "text-justify" : "text-left";

  return (
    <div className={`space-y-3 text-[15px] leading-[1.6] ${textColorClass} ${fontClass || ""}`}>
      {blocks.map((b, idx) => {
        if (b.kind === "h2") {
          return (
            <h3 key={idx} className={`pt-3 text-base font-bold text-left ${pureBlack ? "text-black" : "text-ink"}`}>
              <InlineText text={b.value} pureBlack={pureBlack} />
            </h3>
          );
        }
        if (b.kind === "h3") {
          return (
            <h4 key={idx} className={`pt-2 text-sm font-bold italic text-left ${pureBlack ? "text-black" : "text-ink"}`}>
              <InlineText text={b.value} pureBlack={pureBlack} />
            </h4>
          );
        }
        if (b.kind === "code") {
          return (
            <div key={idx} className="overflow-x-auto rounded-md border border-stone-300 bg-stone-50 text-left">
              {b.value.lang && (
                <div className="border-b border-stone-200 bg-stone-100 px-3 py-1 font-mono text-[10px] uppercase tracking-wider text-stone-600">
                  {b.value.lang}
                </div>
              )}
              <pre className="p-3 font-mono text-xs leading-relaxed text-black whitespace-pre">
                <code>{b.value.code}</code>
              </pre>
            </div>
          );
        }
        if (b.kind === "ul") {
          return (
            <ul key={idx} className={`list-disc space-y-1 pl-6 ${alignClass}`}>
              {b.value.map((it: string, j: number) => (
                <li key={j}>
                  <InlineText text={it} pureBlack={pureBlack} />
                </li>
              ))}
            </ul>
          );
        }
        if (b.kind === "ol") {
          return (
            <ol key={idx} className={`list-decimal space-y-1 pl-6 ${alignClass}`}>
              {b.value.map((it: string, j: number) => (
                <li key={j}>
                  <InlineText text={it} pureBlack={pureBlack} />
                </li>
              ))}
            </ol>
          );
        }
        if (b.kind === "img") {
          figCounter += 1;
          const cap = b.value.caption || `Figure ${figCounter}`;
          const label = cap.toLowerCase().startsWith("figure") ? cap : `Figure ${figCounter}: ${cap}`;
          return (
            <figure
              key={idx}
              className={`py-2 flex flex-col ${centerImages ? "items-center text-center" : "items-start text-left"}`}
            >
              <img
                src={`${API_BASE}/api/assets/${encodeURIComponent(b.value.filename)}`}
                alt={label}
                className="max-h-72 max-w-full rounded border border-stone-200 object-contain"
              />
              <figcaption className={`mt-1.5 text-xs italic ${textColorClass}`}>{label}</figcaption>
            </figure>
          );
        }
        if (b.kind === "table") {
          const rows: string[][] = b.value;
          return (
            <div key={idx} className="overflow-x-auto py-2">
              <table
                className={`border-collapse text-xs ${
                  centerTables ? "mx-auto text-center" : "w-full text-left"
                }`}
              >
                <thead>
                  <tr className="bg-stone-100">
                    {rows[0].map((cell, ci) => (
                      <th
                        key={ci}
                        className={`border border-black px-3 py-1.5 font-bold ${textColorClass} ${
                          centerTables ? "text-center" : "text-left"
                        }`}
                      >
                        <InlineText text={cell} pureBlack={pureBlack} />
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {rows.slice(1).map((row, ri) => (
                    <tr key={ri}>
                      {row.map((cell, ci) => (
                        <td
                          key={ci}
                          className={`border border-black px-3 py-1.5 ${textColorClass} ${
                            centerTables ? "text-center" : "text-left"
                          }`}
                        >
                          <InlineText text={cell} pureBlack={pureBlack} />
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          );
        }
        return (
          <p key={idx} className={alignClass}>
            <InlineText text={b.value} pureBlack={pureBlack} />
          </p>
        );
      })}
    </div>
  );
}

export function DocumentPreview({
  project,
  settings,
  sections,
  compact = false,
}: {
  project: AssignmentProject;
  settings: DocSettings;
  sections: AssignmentSection[];
  compact?: boolean;
}) {
  const template = settings.template || "hec_standard";
  const isHec = template === "hec_standard";
  const isSerif =
    isHec || ["Times New Roman", "Georgia", "Cambria"].includes(settings.font || "Times New Roman");
  const fontClass = isSerif ? "font-serif" : "font-sans";
  const pureBlack = isHec || (settings.text_color || "black") === "black";
  const justify = isHec || (settings.alignment || "justify") === "justify";
  const centerTables = isHec || settings.center_tables !== false;
  const centerImages = isHec || settings.center_images !== false;

  const title = settings.title || project.title || "Untitled Assignment";
  const headingStyle = settings.heading_style || (isHec ? "hec" : "classic");
  const courseDisplay = [settings.course_code, settings.course || project.subject]
    .filter((x) => Boolean(x && x.trim()))
    .join(" — ");

  const logoUrl = settings.logo_filename
    ? `${API_BASE}/api/assets/${encodeURIComponent(settings.logo_filename)}`
    : null;

  const meta = [
    ["Submitted By", settings.student_name],
    ["Roll No. / Reg. No.", settings.student_id],
    ["Section / Class", settings.section],
    ["Semester", settings.semester],
    ["Course Code", settings.course_code],
    ["Course Title", settings.course || project.subject],
    ["Submitted To", settings.instructor],
    ["Submission Date", settings.date],
  ].filter(([, v]) => Boolean(v && String(v).trim())) as [string, string][];

  const refs = (settings.references || "")
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter(Boolean);

  return (
    <div className={`space-y-6 ${fontClass} ${pureBlack ? "text-black" : "text-ink"}`}>
      {/* Cover Page (Classic Framed University Title Page) */}
      {settings.cover_page !== false && (
        <div className="rounded-lg border border-stone-200 bg-white p-5 sm:p-7 shadow-sm">
          {template === "hec_standard" || template === "simple_university" ? (
            <div className="border-[1.5px] border-black px-8 py-12 sm:px-14 sm:py-16">
              <div className="flex flex-col items-center text-center">
                {settings.institution && (
                  <p className="text-xl sm:text-2xl font-bold uppercase tracking-wide text-black">
                    {settings.institution}
                  </p>
                )}
                {settings.department && (
                  <p className="mt-1 text-sm text-black">{settings.department}</p>
                )}
                {logoUrl && (
                  <img
                    src={logoUrl}
                    alt="University logo"
                    className="my-7 h-40 w-auto max-w-[200px] object-contain"
                  />
                )}
                <h2
                  className={`${logoUrl ? "mt-2" : "mt-12"} max-w-lg text-xl font-bold underline underline-offset-4 text-black`}
                >
                  {title}
                </h2>
              </div>

              <div className="mx-auto mt-10 max-w-md space-y-3 text-left text-sm sm:text-[15px] text-black">
                {(courseDisplay || settings.course || project.subject) && (
                  <p>
                    <strong className="font-bold">Subject: </strong>
                    <span className="underline underline-offset-2">
                      {courseDisplay || settings.course || project.subject}
                    </span>
                  </p>
                )}
                {settings.instructor && (
                  <p>
                    <strong className="font-bold">Submitted To: </strong>
                    <span className="underline underline-offset-2">{settings.instructor}</span>
                  </p>
                )}
                {(settings.student_name || settings.student_id) && (
                  <p>
                    <strong className="font-bold">Submitted By: </strong>
                    <span className="underline underline-offset-2">
                      {settings.student_name || settings.student_id}
                    </span>
                    {settings.student_name && settings.student_id ? (
                      <span> ({settings.student_id})</span>
                    ) : null}
                  </p>
                )}
                {(settings.section || settings.semester) && (
                  <p>
                    <strong className="font-bold">
                      {settings.section && settings.semester
                        ? "Section / Semester: "
                        : settings.section
                          ? "Section: "
                          : "Semester: "}
                    </strong>
                    <span className="underline underline-offset-2">
                      {[settings.section, settings.semester].filter(Boolean).join(" · ")}
                    </span>
                  </p>
                )}
                {settings.date && (
                  <p>
                    <strong className="font-bold">Submission Date: </strong>
                    <span className="underline underline-offset-2">{settings.date}</span>
                  </p>
                )}
              </div>
            </div>
          ) : (
            <div className={`py-6 ${template === "custom" ? "text-center" : "text-left"}`}>
              {logoUrl && (
                <div className={`mb-5 flex ${template === "custom" ? "justify-center" : "justify-start"}`}>
                  <img
                    src={logoUrl}
                    alt="University logo"
                    className="h-20 w-auto max-w-[140px] object-contain"
                  />
                </div>
              )}
              {settings.institution && (
                <p className={`text-sm ${pureBlack ? "text-black" : "text-stone-600"}`}>
                  {settings.institution}
                </p>
              )}
              {settings.department && (
                <p className="text-xs text-stone-500">{settings.department}</p>
              )}
              <h2
                className={`mt-4 text-3xl font-bold tracking-tight ${
                  !pureBlack && template === "clean_academic" ? "text-blue-950" : "text-black"
                }`}
              >
                {title}
              </h2>
              <div
                className={`my-5 h-[2px] w-full ${
                  !pureBlack && template === "clean_academic" ? "bg-accent" : "bg-black"
                }`}
              />
              {meta.length > 0 && (
                <dl className="space-y-1.5 text-sm">
                  {meta.map(([label, val]) => (
                    <div key={label} className={template === "custom" ? "" : "flex gap-2"}>
                      <dt className="font-bold inline">{label}:</dt>{" "}
                      <dd className="inline">{val}</dd>
                    </div>
                  ))}
                </dl>
              )}
            </div>
          )}
        </div>
      )}

      {/* Body Sheet */}
      {!compact && (
        <div className="rounded-lg border border-stone-200 bg-white p-8 sm:p-12 shadow-sm space-y-8">
          <div className="flex items-center justify-between border-b border-stone-300 pb-2 text-[11px] text-stone-600">
            <span>{settings.section || settings.department || "Academic Assignment"}</span>
            <span>{courseDisplay || title}</span>
          </div>

          {settings.cover_page === false && (
            <div className="border-b border-black pb-4 text-center">
              {logoUrl && (
                <img
                  src={logoUrl}
                  alt="University logo"
                  className="mx-auto mb-3 h-16 w-auto object-contain"
                />
              )}
              <h2 className="text-xl font-bold text-black">{title}</h2>
              {meta.length > 0 && (
                <p className="mt-1.5 text-xs text-black">
                  {meta.map(([k, v]) => `${k}: ${v}`).join("  |  ")}
                </p>
              )}
            </div>
          )}

          {settings.toc && (
            <div className="rounded border border-stone-300 bg-stone-50 p-4">
              <h3 className="text-sm font-bold text-black mb-2">Table of Contents</h3>
              <ol className="space-y-1 text-xs text-black">
                {sections.map((s, idx) => (
                  <li key={s.id} className="flex justify-between">
                    <span>
                      {idx + 1}. {s.heading || `Question ${s.question_number}`}
                    </span>
                    <span>p. {idx + 2}</span>
                  </li>
                ))}
                {refs.length > 0 && (
                  <li className="flex justify-between">
                    <span>References</span>
                    <span>p. {sections.length + 2}</span>
                  </li>
                )}
              </ol>
            </div>
          )}

          {sections.map((sec, idx) => {
            let label = (sec.heading || `Question ${sec.question_number}`).trim();
            let body = (sec.edited_text || sec.generated_text || "").trim();
            // Deduplicate leading "## Question N: Title" to match DOCX export 1:1
            const leadMatch = body.match(new RegExp(`^##\\s+(Question\\s*${sec.question_number}[^\\n]*)\\n*`, "i"));
            if (leadMatch) {
              if (label.toLowerCase() === `question ${sec.question_number}`.toLowerCase() && leadMatch[1].length > label.length) {
                label = leadMatch[1].trim();
              }
              body = body.slice(leadMatch[0].length).trim();
            }
            const headingText =
              headingStyle === "numbered" && !label.startsWith(`${idx + 1}.`)
                ? `${idx + 1}. ${label}`
                : label;
            return (
              <section key={sec.id} className="space-y-3">
                <h3
                  className={`text-lg font-bold text-left ${
                    !pureBlack && headingStyle === "modern"
                      ? "border-b border-stone-200 pb-1.5 text-blue-950"
                      : "text-black"
                  }`}
                >
                  {headingText}
                </h3>
                <RenderedMarkdown
                  text={body}
                  fontClass={fontClass}
                  justify={justify}
                  pureBlack={pureBlack}
                  centerTables={centerTables}
                  centerImages={centerImages}
                />
              </section>
            );
          })}

          {refs.length > 0 && (
            <section className="space-y-2 border-t border-stone-300 pt-6">
              <h3 className="text-lg font-bold text-black">References</h3>
              <div className={`space-y-2 text-sm text-black ${justify ? "text-justify" : "text-left"}`}>
                {refs.map((r, i) => (
                  <p key={i} className="pl-6 -indent-6">
                    {r}
                  </p>
                ))}
              </div>
            </section>
          )}

          {settings.page_numbers !== false && (
            <div className="border-t border-stone-200 pt-3 text-center text-[11px] text-black">
              Page 1
            </div>
          )}
        </div>
      )}
    </div>
  );
}
