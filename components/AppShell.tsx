"use client";

import React from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  FilePlus2,
  FileText,
  LayoutDashboard,
  Settings,
  ShieldCheck,
} from "lucide-react";
import { cn } from "@/lib/utils";

const NAV_ITEMS = [
  { href: "/", label: "Dashboard", icon: LayoutDashboard },
  { href: "/new", label: "New Assignment", icon: FilePlus2 },
  { href: "/settings", label: "Settings", icon: Settings },
];

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();

  return (
    <div className="flex min-h-screen flex-col lg:flex-row bg-canvas text-ink">
      {/* Dark refined sidebar */}
      <aside className="w-full lg:w-64 shrink-0 bg-rail text-stone-200 border-b lg:border-b-0 lg:border-r border-rail-border flex flex-col">
        <div className="flex items-center justify-between px-5 py-4 lg:py-5 border-b border-rail-border">
          <Link href="/" className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-accent text-white">
              <FileText className="h-4 w-4" />
            </div>
            <div>
              <div className="text-sm font-semibold tracking-tight text-white leading-none">
                Assignment Maker
              </div>
              <div className="mt-1 text-[11px] text-stone-400 leading-none">
                Document Production Studio
              </div>
            </div>
          </Link>
        </div>

        <nav aria-label="Main navigation" className="flex lg:flex-col gap-1 p-3 overflow-x-auto">
          {NAV_ITEMS.map(({ href, label, icon: Icon }) => {
            const active =
              href === "/"
                ? pathname === "/" || pathname.startsWith("/projects")
                : pathname.startsWith(href);
            return (
              <Link
                key={href}
                href={href}
                className={cn(
                  "flex items-center gap-2.5 rounded-lg px-3 py-2 text-sm font-medium transition-colors whitespace-nowrap",
                  active
                    ? "bg-rail-hover text-white"
                    : "text-stone-400 hover:bg-rail-hover/60 hover:text-stone-100"
                )}
              >
                <Icon className={cn("h-4 w-4 shrink-0", active ? "text-blue-400" : "text-stone-400")} />
                {label}
              </Link>
            );
          })}
        </nav>

        <div className="mt-auto hidden lg:block p-4 space-y-3 border-t border-rail-border">
          <div className="rounded-lg bg-rail-hover/80 p-3 border border-rail-border">
            <div className="flex items-center gap-1.5 text-xs font-medium text-stone-200">
              <ShieldCheck className="h-3.5 w-3.5 text-emerald-400 shrink-0" />
              Academic Integrity
            </div>
            <p className="mt-1.5 text-[11px] leading-relaxed text-stone-400">
              Treat generated content as a draft. Review, verify all claims and references, and follow your institution&apos;s AI policy.
            </p>
          </div>
          <p className="px-1 text-[11px] text-stone-500">
            Upload → Understand → Generate → Review → Format → Export
          </p>
        </div>
      </aside>

      {/* Workspace canvas */}
      <main className="min-w-0 flex-1">{children}</main>
    </div>
  );
}
