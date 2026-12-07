"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { Cpu, Layers, Coins, GitPullRequest, Activity } from "lucide-react";

const NAV_ITEMS = [
  { href: "/", label: "Overview", icon: Layers },
  { href: "/arena", label: "Arena", icon: Activity },
  { href: "/contribute", label: "Contribute", icon: GitPullRequest },
  { href: "/treasury", label: "$DIEM Pool", icon: Coins },
];

export function Navbar() {
  const pathname = usePathname();
  return (
    <header className="sticky top-0 z-40 border-b border-slate-800/80 bg-[#07090f]/90 backdrop-blur-md">
      <div className="mx-auto flex h-16 max-w-7xl items-center justify-between px-4 sm:px-6 lg:px-8">
        <Link href="/" className="flex items-center gap-2.5">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg border border-emerald-500/40 bg-emerald-500/10 text-emerald-400">
            <Cpu className="h-4 w-4" />
          </div>
          <div className="flex flex-col">
            <span className="text-sm font-semibold tracking-tight text-white">
              MemoryBenchmark
            </span>
            <span className="font-mono text-[10px] uppercase tracking-widest text-slate-400">
              Pi × LongMemEval-V2 × $DIEM
            </span>
          </div>
        </Link>

        <nav className="flex items-center gap-1">
          {NAV_ITEMS.map(({ href, label, icon: Icon }) => {
            const active = href === "/" ? pathname === "/" : pathname.startsWith(href);
            return (
              <Link
                key={href}
                href={href}
                className={`flex items-center gap-1.5 rounded-md px-3 py-1.5 text-sm font-medium transition-colors ${
                  active
                    ? "bg-slate-800/90 text-white"
                    : "text-slate-400 hover:bg-slate-800/40 hover:text-slate-100"
                }`}
              >
                <Icon className="h-3.5 w-3.5" />
                <span>{label}</span>
              </Link>
            );
          })}
        </nav>

        <div className="hidden items-center gap-2 sm:flex">
          <Link
            href="/arena"
            className="rounded-md border border-emerald-500/40 bg-emerald-500/15 px-3.5 py-1.5 text-xs font-semibold text-emerald-300 transition hover:bg-emerald-500/25"
          >
            Enter Arena →
          </Link>
        </div>
      </div>
    </header>
  );
}
