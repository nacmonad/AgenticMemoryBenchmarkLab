import type { Metadata } from "next";
import { Navbar } from "@/components/Navbar";
import "./globals.css";

export const metadata: Metadata = {
  title: "MemoryBenchmark — Open Agent Memory Arena",
  description:
    "Verifiable, cost-bounded memory benchmarking for coding-agent harnesses (Pi, LongMemEval-V2, Venice $DIEM).",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className="dark">
      <body className="min-h-screen bg-[#07090f] text-slate-100 antialiased">
        <Navbar />
        <main className="min-h-[calc(100vh-4rem)]">{children}</main>
        <footer className="border-t border-slate-800/70 bg-[#05070c] py-8 text-xs text-slate-500">
          <div className="mx-auto flex max-w-7xl flex-col items-center justify-between gap-3 px-4 sm:flex-row sm:px-6 lg:px-8">
            <p className="font-mono">
              membench v0.2 · Pi 1.5.2 · LongMemEval-V2 (Apache-2.0) · Venice $DIEM (Base)
            </p>
            <p>All leaderboard rows are derived from immutable hash-chained gateway records.</p>
          </div>
        </footer>
      </body>
    </html>
  );
}
