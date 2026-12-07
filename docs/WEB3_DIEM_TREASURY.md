# Web3 + AI Architecture: Notary Gateway & `$DIEM` Compute Treasury

This document specifies how `membench` scales from a single researcher's laptop to an open, community-funded memory benchmark arena powered by **Venice AI** and **$DIEM** on **Base**, without making leaderboard rank purchasable or taking unsafe custody of users' tokens.

---

## 1. Why `$DIEM` Uniquely Fits a Public-Goods Benchmark Treasury

On **Base**:
- **VVV:** `0xacfE6019Ed1A7Dc6f7B508C02d1b04ec88cC21bf`
- **DIEM:** `0xF4d97F2da56e8c3098f3a8D538DB630A2606a024`
- **Venice Staking Contract:** `0x321b7ff75154472B18EDb199033fF4D116F340Ff`

Each staked `$DIEM` grants **$1/day of renewing Venice inference credit** (resetting each epoch; unused credit does not roll over). Crucially, **spending the daily inference allowance does not burn the underlying `$DIEM` principal.**

That means contributors can temporarily lend `$DIEM` to power open memory research while keeping **100% principal preservation and withdraw-whenever rights** — a "no-loss compute treasury" whose yield is daily LLM inference.

---

## 2. Routing & Verification: The Notary Gateway

### Do all runs route through our gateway?
- **For private local dev:** **No.** Researchers run `membench gateway serve --mode local` on their own machine with their own key.
- **For verified leaderboard runs & pooled `$DIEM` runs:** **Yes.** Remote runners supply sandbox compute (CPU/Docker/disk) and connect to our hosted **Notary Gateway** (`membench gateway serve --mode notary`).

### Why the Notary Gateway is the Right Trust Boundary

A self-reported log written by the runner who also controls the sandbox is only a *claim* — an attacker could edit transcripts, inject gold answers (LME-V2 is public), or run 20 attempts and submit only the lucky pass. Routing model traffic through the Notary Gateway closes the largest cheating vectors simultaneously:

1. **Zero key exposure:** Remote runners hold a runner signing key and ephemeral **Work Tickets** (`ticket_id`, `session_token`, `benchmark_pack_hash`, `memsys_hash`, `model_pin`, `budget_cap`). They **never** receive Venice API keys.
2. **Observed model I/O:** The Notary Gateway forwards requests to Venice using keys from the `$DIEM` pool, strips Venice balance headers before replying to sandboxes, and appends every exchange to a **hash-chained, Ed25519-signed log** (`prev_hash` + Venice `x-request-id` + Venice `cost`).
3. **No hidden conversation branching:** In `notary` mode, each session token enforces a **linear conversation chain** — request `t` must extend request `t-1` plus the gateway's notarized response `t-1`.
4. **No silent abortion of bad runs:** Every issued Work Ticket whose probe receives a model response is **graded directly from the Notary Gateway's log and collected artifacts**. Unreturned or aborted tickets count against runner reliability and are re-issued to a *different* runner.
5. **Central grading + private held-out split:** Gold answers never leave the coordinator. Official rankings require a **private held-out split** executed only on trusted/lab runners (or attested TEEs later), because public LME-V2 questions can be memorized.
6. **Statistical validator re-runs:** Independent validators re-run a random sample of `Notarized` community cells (using `membench reproduce <bundle>`). Any runner whose scores statistically diverge from validator re-runs loses `Notarized` status.

### Public Verification Tiers

| Tier | Execution Path | Public Visibility | Moves Official Rank? |
|---|---|---|---|
| **`Official`** | Lab/trusted runner + Notary Gateway + includes private held-out split | Public Leaderboard (default) | **Yes** |
| **`Notarized`** | Community runner + Notary Gateway + validator sampling | Public Explorer & Open-Split Board | No (promotable to Official once lab runs held-out split) |
| **`Self-Reported`** | Local gateway + user's own API key, signed bundle uploaded | Unverified / Dev Tab | **Never** |

---

## 3. Two-Stage `$DIEM` Contribution Architecture

### Stage 1 — Zero-Custody Delegated Key Pool (Immediate, Zero Contract Risk)

Contributors keep `$DIEM` in their own dedicated Base wallet and never transfer tokens to any third party:

1. On the web UI (`/treasury`), the contributor connects their wallet (SIWE / WalletConnect).
2. The UI invokes Venice's **`GET/POST /api/v1/api_keys/generate_web3_key`** flow. The user signs a human-readable challenge in their wallet to mint a tightly scoped Venice **`INFERENCE`** key:
   - `consumptionLimit: { diem: N, usd: 0 }` — **both limits set**, because Venice spends in strict order `DIEM → Earned Credits → Bundled Credits → USD`; a DIEM-only cap risks spilling into USD!
   - `limitPeriod: "EPOCH"`
   - `ipAllowlist: [<Notary Gateway static egress IP>]`
   - `expiresAt: <e.g., 30 days>`
3. The encrypted key is registered in the Notary Gateway's wallet pool.
4. **Withdraw / revoke anytime:** The contributor can revoke the key in Venice or move their `$DIEM` on Base at any moment. Their maximum exposure is `N DIEM/day` until revocation/expiry, enforced by Venice itself.
5. **Independent auditability:** Every day, the gateway publishes per-wallet reconciliation statements (`provider_request_id`, tokens, `cost.diem`) that contributors can verify against Venice's `/billing/usage-history` using their own admin key.

### Stage 2 — Non-Custodial Base `$DIEM` Vault (`MemoryArenaDiemVault`)

For frictionless pooled Web3 contributions ("deposit `$DIEM`, withdraw anytime, let the arena spend the daily yield"):

```mermaid
flowchart LR
    DEP["Depositor Wallet\n(Base)"] -- "deposit(DIEM)\nwithdraw(shares) anytime" --> VLT["MemoryArenaDiemVault\n(ERC-4626 + EIP-1271 on Base)"]
    VLT -- "isValidSignature()\n(operator multisig, INFERENCE keys only)" --> VEN["Venice AI\ngenerate_web3_key"]
    VEN -- "Scoped INFERENCE key\n(usd=0, ipAllowlist)" --> GW["Notary Gateway\n($1 x Vault TVL / day)"]
    GW -- "Hash-chained spend\n& benchmark execution" --> ARENA["Standard Queue / Validators\n/ Contributor Quota"]
```

**Core Smart Contract Invariants (Solidity / Foundry on Base):**
1. **100% Principal-Preserving:** Vault shares (`vDIEM`) redeem 1:1 for underlying `$DIEM`. There is **no admin sweep, no fee-on-principal, and no transfer function** capable of moving `$DIEM` anywhere except back to depositors via `withdraw()` / `redeem()`.
2. **Withdraw Whenever:** Depositors call `withdraw(amount)` on Base anytime to reclaim their `$DIEM` principal (accounting only for any unstaking cooldown if the vault interacts with Venice's staking contract; if holding ERC-20 `$DIEM` directly suffices for daily credit, withdrawals are 100% instant!).
3. **EIP-1271 Delegated Inference Signer:** The vault implements EIP-1271 `isValidSignature(hash, sig)`, authorizing a dedicated **Operator Multisig** *strictly* to sign Venice Web3 key-generation challenges for scoped `INFERENCE` keys (`usd: 0`, gateway `ipAllowlist`). The operator can harvest daily inference yield but can never move principal.
4. **On-Chain DIEM-Day Attribution:** Time-weighted vault share balances on Base provide tamper-proof, verifiable **DIEM-day donor credits** without trusting any centralized database.

---

## 4. How Users Consume Pooled `$DIEM` (Without Gaming or Draining It)

Contributors and researchers **never** get open-ended LLM API access from the pool. Pooled `$DIEM` can only execute approved, sandboxed benchmark jobs through the Notary Gateway, partitioned into three daily epoch buckets:

| Daily Pool Bucket | Share | What It Funds | Rules |
|---|---|---|---|
| **1. Standard Official Queue** | **70%** | Approved `memsys/` submissions on the exact standard benchmark allocation (same questions, replicates, per-question budget) | Interleaved round-robin across systems; **money never buys extra ranked runs** |
| **2. Validation & Drift Guards** | **15%** | Random validator re-runs + daily reference cells to detect silent model drift behind Venice model IDs | Funded automatically so integrity never depends on charity |
| **3. Contributor & Researcher Quota** | **15%** | Custom ablations, hyperparameter sweeps (e.g., `soul-log` wake budgets), new benchmark pilots, and private dev runs | Allocated proportionally to verified **DIEM-days** contributed (plus maintainer research grants); visibly tagged and **excluded from Official Leaderboard rank** |

**Anti-drain & anti-sybil guardrails:**
- Every new `memsys/` must pass static lint + free offline synthetic smoke test before consuming a single cent of pooled `$DIEM`.
- Every trial has a hard per-question budget cap; whole-session admission prevents half-finished waste.
- No tradable governance/compute token in Stage 1–2 — use non-transferable DIEM-day credits and public attribution so the benchmark never degenerates into token-farming theater.

---

## 5. Mandatory Live Verification Checklist (Before Stage 1/2 Launch)

Before deploying pooled lending or writing the Base Vault contract, verify these five facts live against Venice with a throwaway wallet/key:

1. **Terms of Service:** Confirm with Venice that pooling capped `INFERENCE` keys (Stage 1) or vault-backed keys (Stage 2) for an open-source public benchmark is permitted under Venice ToS.
2. **`consumptionLimit.usd = 0` semantics:** Verify live that setting `usd: 0` strictly blocks fallback to USD/bundled credits once daily `diem` is exhausted (returning HTTP `402`), rather than meaning "unlimited".
3. **`consumptionLimit.diem` enforcement:** Verify that a key-level epoch DIEM cap triggers `402 API_KEY_DIEM_SPEND_LIMIT_EXCEEDED` cleanly.
4. **Actual epoch reset clock:** Confirm `GET /api_keys/rate_limits` (`nextEpochBegins`) matches empirical balance resets (v1's laptop run observed a reset near midnight EST rather than 00:00 UTC — always trust the live endpoint!).
5. **EIP-1271 & `$DIEM` holding rules (Stage 2 gate):** Verify whether `POST /api/v1/api_keys/generate_web3_key` accepts EIP-1271 smart-contract signatures directly, and whether holding ERC-20 `$DIEM` in a contract unlocks daily credit immediately or requires an explicit stake/cooldown step.
