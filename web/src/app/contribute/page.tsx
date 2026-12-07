import {
  Coins,
  Server,
  Sparkles,
  FileCode2,
  ArrowLeftRight,
  ShieldCheck,
  Terminal,
  CheckCircle2,
} from "lucide-react";

function CodeBlock({ title, code }: { title: string; code: string }) {
  return (
    <div className="mt-4 overflow-hidden rounded-lg border border-slate-800 bg-[#06080e]">
      <div className="flex items-center gap-2 border-b border-slate-800 bg-[#0b101b] px-3 py-1.5 font-mono text-[11px] text-slate-400">
        <Terminal className="h-3 w-3 text-emerald-400" />
        <span>{title}</span>
      </div>
      <pre className="overflow-x-auto p-3.5 font-mono text-xs leading-relaxed text-slate-200">
        <code>{code}</code>
      </pre>
    </div>
  );
}

export default function ContributePage() {
  return (
    <div className="mx-auto max-w-5xl px-4 py-12 sm:px-6 lg:px-8">
      <div className="border-b border-slate-800 pb-8">
        <div className="font-mono text-xs uppercase tracking-widest text-amber-400">
          Open Research Collective
        </div>
        <h1 className="mt-2 text-3xl font-bold text-white sm:text-4xl">
          How to Contribute to MemoryBenchmark
        </h1>
        <p className="mt-3 max-w-3xl text-sm leading-relaxed text-slate-300">
          Whether you hold idle daily <strong>$DIEM</strong> inference yield on Base, have spare
          Docker compute, design adversarial memory scenarios, or build cross-harness memory
          substrates like <code className="text-emerald-300">soul-log</code> or{" "}
          <code className="text-emerald-300">uniichat</code>, every contribution is verifiable and
          attributed without ever making leaderboard rank purchasable.
        </p>

        {/* Quick Jump Pills */}
        <div className="mt-6 flex flex-wrap gap-2 font-mono text-xs">
          {[
            ["#diem", "1. Contribute $DIEM"],
            ["#runs", "2. Agent Runs"],
            ["#both", "3. Both ($DIEM + Runner)"],
            ["#scenarios", "4. Scenario Design"],
            ["#handoff", "5. Memory & Handoff Proficiency"],
          ].map(([href, label]) => (
            <a
              key={href}
              href={href}
              className="rounded-md border border-slate-700 bg-slate-900 px-3 py-1.5 text-slate-200 transition hover:border-emerald-500/50 hover:text-emerald-300"
            >
              {label}
            </a>
          ))}
        </div>
      </div>

      <div className="mt-10 space-y-10">
        {/* Track 1: Contribute $DIEM */}
        <section
          id="diem"
          className="scroll-mt-24 rounded-xl border border-amber-500/30 bg-[#0e131f] p-6"
        >
          <div className="flex items-center gap-3">
            <div className="rounded-lg border border-amber-500/40 bg-amber-500/15 p-2 text-amber-400">
              <Coins className="h-5 w-5" />
            </div>
            <div>
              <span className="font-mono text-[11px] uppercase text-amber-400">Track 01</span>
              <h2 className="text-xl font-bold text-white">
                Contribute $DIEM (No-Loss Daily Compute Lending)
              </h2>
            </div>
          </div>

          <p className="mt-4 text-sm leading-relaxed text-slate-300">
            Each staked <strong>$DIEM</strong> on Base grants <strong>$1/day</strong> of renewing
            Venice AI inference credit that expires unused at epoch reset. Spending that daily yield
            never burns your underlying <strong>$DIEM</strong> principal.
          </p>

          <div className="mt-4 grid gap-4 md:grid-cols-2">
            <div className="rounded-lg border border-slate-800 bg-[#090d16] p-4">
              <h3 className="text-xs font-bold uppercase tracking-wider text-amber-300">
                Stage 1 — Zero-Custody Delegated Key (Live Today)
              </h3>
              <ul className="mt-2 space-y-1.5 text-xs text-slate-300">
                <li className="flex items-start gap-2">
                  <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-400" />
                  <span>Keep $DIEM in your own dedicated Base wallet; never transfer principal.</span>
                </li>
                <li className="flex items-start gap-2">
                  <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-400" />
                  <span>
                    Mint a scoped Venice <code>INFERENCE</code> key via{" "}
                    <code>generate_web3_key</code> with{" "}
                    <code>consumptionLimit: &#123; diem: N, usd: 0 &#125;</code>,{" "}
                    <code>limitPeriod: &quot;EPOCH&quot;</code>, expiry, and gateway{" "}
                    <code>ipAllowlist</code>.
                  </span>
                </li>
                <li className="flex items-start gap-2">
                  <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-400" />
                  <span>
                    Revoke anytime in Venice or move your $DIEM on Base. Audit daily reconciliation
                    statements matched by <code>x-request-id</code>.
                  </span>
                </li>
              </ul>
            </div>

            <div className="rounded-lg border border-slate-800 bg-[#090d16] p-4">
              <h3 className="text-xs font-bold uppercase tracking-wider text-emerald-300">
                Stage 2 — Base ERC-4626 $DIEM Vault (Roadmap)
              </h3>
              <ul className="mt-2 space-y-1.5 text-xs text-slate-300">
                <li className="flex items-start gap-2">
                  <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-400" />
                  <span>
                    Deposit <code>$DIEM</code> into a minimal principal-preserving vault on Base;
                    call <code>withdraw()</code> whenever you want 100% of principal back.
                  </span>
                </li>
                <li className="flex items-start gap-2">
                  <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-400" />
                  <span>
                    EIP-1271 operator role can sign only scoped <code>INFERENCE</code> (
                    <code>usd: 0</code>) challenges — never transfer principal.
                  </span>
                </li>
                <li className="flex items-start gap-2">
                  <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-400" />
                  <span>
                    Earn verifiable on-chain <strong>DIEM-day credits</strong> unlocking the 15%
                    researcher ablation quota.
                  </span>
                </li>
              </ul>
            </div>
          </div>
        </section>

        {/* Track 2: Agent Runs */}
        <section
          id="runs"
          className="scroll-mt-24 rounded-xl border border-sky-500/30 bg-[#0e131f] p-6"
        >
          <div className="flex items-center gap-3">
            <div className="rounded-lg border border-sky-500/40 bg-sky-500/15 p-2 text-sky-400">
              <Server className="h-5 w-5" />
            </div>
            <div>
              <span className="font-mono text-[11px] uppercase text-sky-400">Track 02</span>
              <h2 className="text-xl font-bold text-white">
                Contribute Agent Runs (Community Runner Nodes)
              </h2>
            </div>
          </div>

          <p className="mt-4 text-sm leading-relaxed text-slate-300">
            Supply Docker CPU/disk to run isolated Pi sandboxes against our hosted{" "}
            <strong>Notary Gateway</strong> (or run locally with your own key for{" "}
            <code>Self-Reported</code> experiments). Community runners receive ephemeral Work
            Tickets and <strong>never hold Venice API keys</strong>; every model exchange is
            notarized and linear-chain verified by the gateway.
          </p>

          <CodeBlock
            title="Spin up the minimal Gateway + Worker stack via Docker Compose"
            code={`# 1. Build the pinned Pi 1.5.2 + Node 22.19 + Bun sandbox image
docker build -t membench-pi:1.5.2 src/membench/sandbox/docker

# 2. Configure .env (VENICE_API_KEY + MEMBENCH_GATEWAY_ADMIN_KEY) and start gateway + web
cp .env.example .env
docker compose up -d gateway web

# 3. Run a synthetic or LongMemEval-V2 batch on the worker & export to the UI
docker compose run --rm worker lme2 synth --out /data/data-packs/lme2-synth
docker compose run --rm worker batch launch /app/configs/lme2-venice.example.toml --home /data
docker compose run --rm worker index --rebuild --home /data --export-public /public-data`}
          />
        </section>

        {/* Track 3: Both */}
        <section
          id="both"
          className="scroll-mt-24 rounded-xl border border-emerald-500/30 bg-[#0e131f] p-6"
        >
          <div className="flex items-center gap-3">
            <div className="rounded-lg border border-emerald-500/40 bg-emerald-500/15 p-2 text-emerald-400">
              <Sparkles className="h-5 w-5" />
            </div>
            <div>
              <span className="font-mono text-[11px] uppercase text-emerald-400">Track 03</span>
              <h2 className="text-xl font-bold text-white">
                Contribute Both ($DIEM + Runner Node)
              </h2>
            </div>
          </div>

          <p className="mt-4 text-sm leading-relaxed text-slate-300">
            Pairing a scoped <code>$DIEM</code> key with your own Docker worker gives the highest
            throughput with full notarization: your machine supplies isolated sandbox execution
            while your model traffic routes through the Notary Gateway under your capped key,
            automatically reconciling against Venice&apos;s daily usage history and advancing your
            researcher ablation quota.
          </p>

          <div className="mt-4 flex items-center gap-2 rounded-lg border border-emerald-500/20 bg-emerald-500/5 px-4 py-3 text-xs text-emerald-200">
            <ShieldCheck className="h-4 w-4 shrink-0 text-emerald-400" />
            <span>
              <strong>Zero-waste scheduling:</strong> Declare your active hours &amp; daily DIEM
              cap — the Allowance Scheduler packs whole trials into your window and resumes any
              402-paused cell from its last SHA-256 checkpoint on the next epoch.
            </span>
          </div>
        </section>

        {/* Track 4: Scenario & Benchmark Design */}
        <section
          id="scenarios"
          className="scroll-mt-24 rounded-xl border border-violet-500/30 bg-[#0e131f] p-6"
        >
          <div className="flex items-center gap-3">
            <div className="rounded-lg border border-violet-500/40 bg-violet-500/15 p-2 text-violet-400">
              <FileCode2 className="h-5 w-5" />
            </div>
            <div>
              <span className="font-mono text-[11px] uppercase text-violet-400">Track 04</span>
              <h2 className="text-xl font-bold text-white">
                Scenario &amp; Benchmark Design (`BenchmarkAdapter`)
              </h2>
            </div>
          </div>

          <p className="mt-4 text-sm leading-relaxed text-slate-300">
            LongMemEval-V2&apos;s 451 public questions are only the baseline. We actively encourage
            researchers to contribute new multi-session coding tasks, staleness/world-change traps
            (like <code>relay-moved</code>), resume-half-finished tasks (like{" "}
            <code>release-resume</code>), and rotating private held-out suites.
          </p>

          <ul className="mt-4 grid gap-2 text-xs text-slate-300 sm:grid-cols-2">
            <li className="rounded-lg border border-slate-800 bg-[#090d16] p-3">
              <strong className="text-white">Gold-answer isolation:</strong> Gold answers &amp;
              private metadata must never enter any sandbox mount or probe file (verified by static
              exposure tests).
            </li>
            <li className="rounded-lg border border-slate-800 bg-[#090d16] p-3">
              <strong className="text-white">Floor &amp; Ceiling pairs:</strong> Always define{" "}
              <code>none</code> on <code>mem</code> (floor) alongside <code>raw</code> or{" "}
              <code>oracle</code> (ceiling).
            </li>
            <li className="rounded-lg border border-slate-800 bg-[#090d16] p-3">
              <strong className="text-white">Synthetic micro pack:</strong> Ship{" "}
              <code>build_synthetic_pack()</code> so CI verifies the entire compile → sandbox →
              grade path offline in seconds.
            </li>
            <li className="rounded-lg border border-slate-800 bg-[#090d16] p-3">
              <strong className="text-white">Hardened grading:</strong> Never silently score HTTP
              400/402 or empty reader outputs as <code>0</code> — emit <code>grader_error</code>.
            </li>
          </ul>
          <p className="mt-3 font-mono text-xs text-slate-400">
            Full contract: <code>docs/CONTRIBUTING_BENCHMARK.md</code>
          </p>
        </section>

        {/* Track 5: Memory Systems & Handoff Proficiency */}
        <section
          id="handoff"
          className="scroll-mt-24 rounded-xl border border-rose-500/30 bg-[#0e131f] p-6"
        >
          <div className="flex items-center gap-3">
            <div className="rounded-lg border border-rose-500/40 bg-rose-500/15 p-2 text-rose-400">
              <ArrowLeftRight className="h-5 w-5" />
            </div>
            <div>
              <span className="font-mono text-[11px] uppercase text-rose-400">Track 05</span>
              <h2 className="text-xl font-bold text-white">
                Memory Systems &amp; Handoff Proficiency (`MemsysPlugin` &amp; Cross-Harness)
              </h2>
            </div>
          </div>

          <p className="mt-4 text-sm leading-relaxed text-slate-300">
            Submit any memory architecture as a self-contained folder under{" "}
            <code>memsys/&lt;name&gt;/</code> with a <code>memsys.toml</code> manifest — whether
            flat markdown (<code>notes</code>), hierarchical summary trees (<code>uniichat</code>),
            abliterated/pruned stores, or SoulVault&apos;s canonical CRDT log (<code>soul-log</code>
            ).
          </p>

          <div className="mt-4 rounded-lg border border-rose-500/20 bg-rose-500/5 p-4 text-xs text-slate-200">
            <strong className="text-rose-300">What is Handoff Proficiency?</strong> Real agents
            die, respawn in clean containers, or switch harnesses mid-project. Because{" "}
            <code>membench</code> wipes all state outside <code>/memlab/memory</code> after every{" "}
            <code>stop</code> phase and checkpoints <code>/memlab/memory</code> by SHA-256, we
            directly measure:
            <ol className="mt-2 list-inside list-decimal space-y-1 text-slate-300">
              <li>
                <strong>Session Handoff:</strong> Clean container kill → restore checkpoint → resume
                half-finished work (<code>release-resume</code> &amp; multi-session LME-V2).
              </li>
              <li>
                <strong>Cross-Harness Handoff:</strong> Set <code>harness = &quot;pi&quot;</code>{" "}
                and <code>probe_harness = &quot;claude-code&quot;</code> (or OpenClaw) to verify
                that a memory substrate carries knowledge across completely different agent
                harnesses without lock-in.
              </li>
              <li>
                <strong>Restore &amp; Settle Overhead:</strong> Measured per session via{" "}
                <code>start_ms</code>, <code>settle_ms</code>, <code>export_ms</code>, and{" "}
                <code>component=&quot;memory&quot;</code> DIEM spend.
              </li>
            </ol>
          </div>

          <CodeBlock
            title="Validate a new memory system plugin before submitting a PR"
            code={`# 1. Static manifest, license, runtime, and file checks
membench memsys validate my-memsys

# 2. Run offline synthetic smoke + leak scan + checkpoint-restore test
pytest tests/unit/test_memsys_and_sandbox.py tests/e2e/test_milestone3_e2e.py

# See docs/CONTRIBUTING_MEMSYS.md and docs/CONTRIBUTING_HARNESS.md for full specs.`}
          />
        </section>
      </div>
    </div>
  );
}
