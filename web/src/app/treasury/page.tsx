import Link from "next/link";
import { Coins, ShieldCheck, ExternalLink, Lock, ArrowRight } from "lucide-react";
import { loadTreasury } from "@/lib/data";

export default function TreasuryPage() {
  const treasury = loadTreasury();
  const usedPct =
    treasury.daily_pool_capacity_diem > 0
      ? Math.min(100, (treasury.total_observed_diem_spent / treasury.daily_pool_capacity_diem) * 100)
      : 0;

  return (
    <div className="mx-auto max-w-6xl px-4 py-12 sm:px-6 lg:px-8">
      <div className="flex flex-col justify-between gap-4 border-b border-slate-800 pb-8 sm:flex-row sm:items-end">
        <div>
          <div className="font-mono text-xs uppercase tracking-widest text-amber-400">
            Web3 + AI Compute Pool · {treasury.network}
          </div>
          <h1 className="mt-2 text-3xl font-bold text-white">$DIEM Inference Treasury</h1>
          <p className="mt-2 max-w-2xl text-sm text-slate-300">
            No-loss public-goods inference funding: staked <strong>$DIEM</strong> yields{" "}
            <strong>$1/DIEM/day</strong> of renewing Venice compute without burning depositor
            principal. Every request is hash-chained and reconciled against Venice usage history.
          </p>
        </div>
        <Link
          href="/contribute#diem"
          className="inline-flex items-center gap-2 rounded-lg border border-amber-500/40 bg-amber-500/15 px-4 py-2.5 text-xs font-semibold text-amber-300 transition hover:bg-amber-500/25"
        >
          <Coins className="h-4 w-4" />
          <span>Lend Daily $DIEM</span>
          <ArrowRight className="h-3.5 w-3.5" />
        </Link>
      </div>

      {/* Pool Stats */}
      <div className="mt-8 grid gap-4 sm:grid-cols-3">
        <div className="rounded-xl border border-slate-800 bg-[#0e131f] p-5">
          <div className="font-mono text-xs uppercase text-slate-400">Daily Pool Capacity</div>
          <div className="mt-2 font-mono text-3xl font-bold text-amber-400">
            {treasury.daily_pool_capacity_diem.toFixed(2)}{" "}
            <span className="text-sm font-normal text-slate-400">DIEM/day</span>
          </div>
          <div className="mt-3 h-2 w-full overflow-hidden rounded-full bg-slate-800">
            <div style={{ width: `${usedPct}%` }} className="h-full bg-amber-400" />
          </div>
          <div className="mt-1.5 font-mono text-[11px] text-slate-400">
            {treasury.total_observed_diem_spent.toFixed(5)} DIEM observed in snapshot
          </div>
        </div>

        <div className="rounded-xl border border-slate-800 bg-[#0e131f] p-5">
          <div className="font-mono text-xs uppercase text-slate-400">Notarized Paid Calls</div>
          <div className="mt-2 font-mono text-3xl font-bold text-white">
            {treasury.total_observed_requests.toLocaleString()}
          </div>
          <div className="mt-2 text-xs text-slate-400">
            Matched per-request via Venice <code>x-request-id</code>
          </div>
        </div>

        <div className="rounded-xl border border-slate-800 bg-[#0e131f] p-5">
          <div className="font-mono text-xs uppercase text-slate-400">Vault Architecture</div>
          <div className="mt-2 flex items-center gap-1.5 text-sm font-semibold text-emerald-300">
            <ShieldCheck className="h-4 w-4" />
            <span>Principal-Preserving</span>
          </div>
          <p className="mt-1.5 text-xs text-slate-400">{treasury.contracts.vault_status}</p>
        </div>
      </div>

      {/* Allocation Buckets */}
      <div className="mt-8 rounded-xl border border-slate-800 bg-[#0e131f] p-6">
        <div className="flex items-center justify-between">
          <div>
            <h2 className="text-sm font-semibold text-white">
              Daily Allowance Allocation Policy (Unbuyable Leaderboard Guard)
            </h2>
            <p className="mt-1 text-xs text-slate-400">
              Users never receive raw LLM keys; pooled $DIEM only executes sandboxed benchmark jobs.
            </p>
          </div>
          <Lock className="h-4 w-4 text-emerald-400" />
        </div>

        <div className="mt-4 flex h-3 w-full overflow-hidden rounded-full bg-slate-800">
          <div style={{ width: "70%" }} className="bg-emerald-400" />
          <div style={{ width: "15%" }} className="bg-sky-400" />
          <div style={{ width: "15%" }} className="bg-amber-400" />
        </div>

        <div className="mt-5 grid gap-4 md:grid-cols-3">
          {treasury.allocation_buckets.map((b, i) => {
            const dot = i === 0 ? "bg-emerald-400" : i === 1 ? "bg-sky-400" : "bg-amber-400";
            return (
              <div key={b.name} className="rounded-lg border border-slate-800 bg-[#090d16] p-4">
                <div className="flex items-center justify-between">
                  <span className="flex items-center gap-2 text-xs font-semibold text-white">
                    <span className={`h-2.5 w-2.5 rounded-full ${dot}`} />
                    {b.name}
                  </span>
                  <span className="font-mono text-xs font-bold text-slate-200">{b.share_pct}%</span>
                </div>
                <p className="mt-2 text-xs text-slate-400">{b.purpose}</p>
              </div>
            );
          })}
        </div>
      </div>

      {/* On-Chain Base Contracts */}
      <div className="mt-8 rounded-xl border border-slate-800 bg-[#0e131f] p-6">
        <h2 className="text-sm font-semibold text-white">Base Network Contracts</h2>
        <div className="mt-4 divide-y divide-slate-800/80 font-mono text-xs">
          {[
            ["$DIEM Token (ERC-20)", treasury.contracts.diem_token],
            ["$VVV Token (ERC-20)", treasury.contracts.vvv_token],
            ["Venice Staking Contract", treasury.contracts.venice_staking],
          ].map(([label, addr]) => (
            <div key={label} className="flex flex-wrap items-center justify-between gap-2 py-3">
              <span className="text-slate-400">{label}</span>
              <a
                href={`https://basescan.org/address/${addr}`}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1.5 text-emerald-300 hover:text-emerald-200"
              >
                <span>{addr}</span>
                <ExternalLink className="h-3 w-3" />
              </a>
            </div>
          ))}
        </div>
      </div>

      {/* Wallet Epoch Ledger Table */}
      <div className="mt-8 overflow-hidden rounded-xl border border-slate-800 bg-[#0e131f]">
        <div className="border-b border-slate-800 px-5 py-4">
          <h2 className="text-sm font-semibold text-white">Observed Wallet-Epoch Spend Ledger</h2>
          <p className="text-xs text-slate-400">
            Reconciled from Gateway v2&apos;s hash-chained <code>ledger.jsonl</code>.
          </p>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-left font-mono text-xs">
            <thead className="border-b border-slate-800 bg-[#0a0e18] text-[11px] uppercase text-slate-400">
              <tr>
                <th className="px-4 py-3">Epoch (UTC)</th>
                <th className="px-4 py-3">Wallet Label</th>
                <th className="px-4 py-3 text-right">Requests</th>
                <th className="px-4 py-3 text-right">Spent DIEM</th>
                <th className="px-4 py-3 text-right">Spent USD</th>
                <th className="px-4 py-3 text-right">Reserved DIEM</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {treasury.wallet_epochs.length === 0 ? (
                <tr>
                  <td colSpan={6} className="px-4 py-8 text-center text-slate-500">
                    No wallet epochs recorded in this snapshot yet.
                  </td>
                </tr>
              ) : (
                treasury.wallet_epochs.map((w) => (
                  <tr key={`${w.wallet_id}-${w.epoch_id}`} className="hover:bg-slate-800/30">
                    <td className="px-4 py-3 text-slate-300">{w.epoch_id}</td>
                    <td className="px-4 py-3 font-semibold text-white">{w.wallet_id}</td>
                    <td className="px-4 py-3 text-right text-slate-300">{w.request_count}</td>
                    <td className="px-4 py-3 text-right text-amber-300">
                      {w.spent_diem.toFixed(6)}
                    </td>
                    <td className="px-4 py-3 text-right text-slate-400">
                      {w.spent_usd.toFixed(6)}
                    </td>
                    <td className="px-4 py-3 text-right text-slate-500">
                      {w.reserved_diem.toFixed(6)}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
