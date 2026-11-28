# Postfiatd amendment-watch agent integration pack

A polling agent that watches postfiatd amendment votes and turns them
into timed alerts wired to the emergency-stop runbooks, pinned to
commit `0085a1ff885d6a446369cf73a4430f75af22be55` (2026-10-10, 1.0.9),
with a live lab network, 8 drill records, and a claim-to-evidence
index. This pack extends the emergency-stop assessment of the same
tree: it automates that pack's detect stage and emits the halt
command; it does not repeat the assessment.

## Headline results

- **The ledger `Amendments` object is the decision source.** It
  records majorities and the enabled set; the `feature` RPC's vote
  counts are only the node's last tally snapshot, and they are
  admin-only (A-01, A-05, A-16).
- **`server_info` is silent for a supported amendment.** Its
  amendment warnings fire only for unsupported majorities — an
  agent that waits for a warning will never see a supported
  amendment activate (A-03, A-04).
- **Per-validator votes are invisible to a JSON-RPC poller.** They
  exist only on the WebSocket `validations` stream, which this
  agent does not use; the gap is labelled UNTESTABLE, not papered
  over (A-09, U-01).
- **The veto window is real and measurable.** In the lab the agent
  raised WARN at the majority, ACT with 300 s of hold left, and the
  veto executed from the ACT alert's command prevented activation;
  the same procedure after the hold changed nothing (D-05–D-08).
- **The agent never issues a veto itself.** It emits the exact veto
  command JSON; the operator executes it (A-17).
- **8/8 live drills pass, each scenario twice** (see §4 below and
  `drills/`).
- **Unit tests: 13/13 pass** (`sh scripts/run_all.sh`).
- **Fresh-clone reproduction: byte-identical** — see
  `outputs/reproduction/COMPARISON.md`. A CI workflow
  (`.github/workflows/reproduce.yml`) runs the same check on push.

## The six deliverables

1. **Published post** — `post.md` (also rendered as `post.pdf`):
   how activation works, the agent design, drill results, runbooks.
2. **PDF** — `post.pdf`: rendered PDF of the same post.
3. **Reproduction environment + commands** — this README,
   `docs/methodology.md`, and `scripts/run_all.sh` /
   `scripts/clean_reproduce.sh`. The harness is pure Python 3
   standard library, no network, no package manager.
4. **Rerunnable checks and outputs** — `scripts/harness/` and
   `outputs/` (unedited `threshold_model.json`, `run_all.log`).
5. **Observed drill runs** — `drills/` (per-drill `record.json`,
   unedited `rpc.log`, agent `alerts.jsonl` and `agent-stdout.log`;
   4 scenarios × 2 runs plus the seed-generation record).
6. **SHA-256 digests** — `SHA256SUMS` (full 64-hex values; verify
   with `sh scripts/verify_digests.sh`).

## What is in this pack

| Path | Contents |
|---|---|
| `post.md` / `post.pdf` | The published post and its PDF rendering |
| `PINNED-SOURCES.md` | Pinned commit, vendored-file manifest, external specifications |
| `docs/claim-evidence-index.md` | Every substantive claim with label and evidence pointer |
| `docs/methodology.md` | Pinning, lab topology, models, label discipline, limitations |
| `docs/runbook-agent.md` | Runbook: run the agent, read the alerts, execute the veto, confirm the halt, recover after a late veto |
| `scripts/run_all.sh` | Runs the full harness, preserves unedited outputs |
| `scripts/run_agent_drills.sh` | Runs all 8 live drills on the reference build (~85 min) |
| `scripts/verify_digests.sh` | Verifies every shipped file against `SHA256SUMS` (excludes `outputs/run_all.log` and `outputs/reproduction/COMPARISON.md` — see `docs/methodology.md`) |
| `scripts/clean_reproduce.sh` | Fresh-clone reproduction from the pack alone (no network, no other repo, no Conan, no package manager) |
| `scripts/harness/` | `agent.py`, `agent_drills.py`, `lab.py`, `test_agent.py`, `threshold_model.py`, `md_to_pdf.py` (stdlib only) |
| `.github/workflows/reproduce.yml` | CI: runs the fresh-clone check on push |
| `evidence/pinned-sources/` | Verbatim copies of the 32 cited pinned files |
| `evidence/pinned-tree-manifest.json` | Per-file blob SHA-1, size, SHA-256 for the vendored files |
| `evidence/pinned-tree-paths.txt` | Full 1,783-path listing of the pinned tree |
| `outputs/` | Unedited harness outputs (`threshold_model.json`, `run_all.log`) |
| `outputs/reproduction/COMPARISON.md` | Fresh-clone byte-comparison result |
| `drills/` | Per-drill run records (`record.json`, unedited `rpc.log`, `alerts.jsonl`, `agent-stdout.log`) |
| `SHA256SUMS` | Full SHA-256 digests of every shipped file (excludes `outputs/run_all.log` and `outputs/reproduction/COMPARISON.md`) |

## Live drill results

Reference build: `postfiatd` 1.0.9,
`912ed6e460f67b0a1793a58d85acc996f97dfe64389ee0dcc6302083c5edf727`
(1,429,644,744 bytes), pinned commit, Release. Drill subject:
`PF_ValidatorVoteTracking` (`Supported::yes`, `DefaultNo`).
Lab: single standalone node, network ID 0, 15-minute hold
(`[amendment_majority_time]` floor). Full records:
`drills/*/record.json` with unedited `rpc.log` and the agent's
`alerts.jsonl`. Total wall time for all eight drills is about 85
minutes.

### Vote-up

- **Run 1:** genesis vetoed → un-veto at ledger 2 → agent WATCH
  alert (alert_id 2). Final: `vetoed: false`, `enabled: false`.
  Genesis hash `8D99ECCB48F41B7BBE27989D68363ABAA9523BD9CCB696BB44F8E2FEDC3C3792`.
  Wall 26.1 s.
- **Run 2:** same procedure, same outcome (WATCH alert_id 2).
  Genesis hash `080403712CCAD1514BD5D701959785B9ECCA24614544354256CE4A0D33BFCCD8`.
  Wall 26.0 s.

### Majority recorded

- **Run 1:** vote-up → close past flag 256 → majority recorded at
  ledger 257 (CloseTime 849194875, 1/1 validations, threshold 1) →
  agent WARN alert (alert_id 3), expected activation 1795880575,
  seconds remaining 996 (skew +96 s). Wall 187.5 s.
- **Run 2:** same procedure, same outcome (CloseTime 849195063,
  expected activation 1795880763, WARN alert_id 3, seconds
  remaining 996, skew +96 s). Wall 187.3 s.

### Veto in time

- **Run 1:** majority at ledger 257 (CloseTime 849195253) → WARN →
  ACT (alert_id 4, verdict IN_WINDOW, seconds remaining 297) →
  veto executed from the ACT alert's command at ledger 257 →
  close past flag 512 → CLEARED alert (alert_id 5). Final:
  `enabled: false`, majority absent. Wall 1050.6 s.
- **Run 2:** same procedure, same outcome (CloseTime 849196303,
  ACT alert_id 4, seconds remaining 296 at ACT, veto at ledger
  257, CLEARED alert_id 5). Wall 1050.4 s.

### Veto too late

- **Run 1:** majority at ledger 257 (CloseTime 849197353) → WARN →
  full 15-minute hold slept out → close past flag 512 →
  `enabled: true` at ledger 513 → TOO_LATE alert (alert_id 5) →
  veto executed anyway at ledger 513 → still `enabled: true`
  after 3 further closes. Wall 1277.0 s.
- **Run 2:** same procedure, same outcome (CloseTime 849200723,
  expected activation 1795886423, WARN alert_id 3, seconds remaining
  996, skew +96 s, TOO_LATE alert_id 5, veto at ledger 513, still
  `enabled: true` after 3 further closes). Wall 1269.1 s.

### Unit tests (agent)

13 tests, 0 failures (`sh scripts/run_all.sh`): vote-up detection,
majority detection (including from the Amendments object alone),
act-threshold boundary (exactly at threshold emits ACT, threshold+1
is WARN only, one ACT per majority), cleared detection, too-late
detection (both hold-expired and enabled-after-majority), state-file
resume (no re-emission, alert IDs continue), malformed replies, and
per-poll summary lines.

## Lab artifacts recorded as findings

- **Ledger-clock skew.** In standalone mode each `ledger_accept`
  stamps a close time of at least the previous close time + 1 s, so
  during the rapid close loop to the first flag ledger the ledger
  clock gains on the wall clock — about 0.4 s per close on this
  machine (96–99 s measured across the completed majority drills).
  A WARN alert's `seconds_remaining` can therefore exceed the 900 s
  hold by the accumulated skew; the drill bound is
  `0 < remaining <= hold + 256`, and each majority drill records the
  measured skew. On a live network, ledger close times track wall
  time. The first majority attempt caught this (its assertion used
  the unadjusted bound and failed at 997); the bound was fixed and
  the run repeated.
- **Veto timing is conservative.** Because the ledger clock freezes
  while no ledgers close, the agent's wall-clock ACT fires earlier
  in ledger time than the threshold suggests; the veto is executed
  with ledger-time margin to spare. The drills assert the outcome,
  not the exact firing second.
- **Interrupted run.** The first veto-too-late run 2 attempt was
  interrupted by a VM reboot at 23:45 WIB on 28 Nov 2026 (system
  boot 16:45 UTC, confirmed by `uptime`); the runner and its node
  were killed mid-drill at ledger seq ~416. It was re-run from
  scratch after the reboot and passed. The interrupted partial
  record is preserved outside the pack.

## Reproduce it

```
sh scripts/run_all.sh            # unit tests + threshold model + digest check (stdlib only)
sh scripts/run_agent_drills.sh   # all 8 live drills (~85 min, needs the reference build)
sh scripts/verify_digests.sh     # SHA-256 verification against SHA256SUMS
sh scripts/clean_reproduce.sh    # fresh-copy reproduction, twice
```

The deterministic harness is pure Python 3 standard library, no
network, no package manager. Live drills need the reference build;
see `docs/methodology.md` for the lab topology and the drill
commands, and `scripts/harness/agent.py --help` for the agent's
options. Full SHA-256 digests of every shipped file: `SHA256SUMS`.
Fresh-clone byte comparison: `outputs/reproduction/COMPARISON.md`.

## Primary sources

- postfiatd, commit `0085a1ff885d6a446369cf73a4430f75af22be55`
  (2026-10-10, 1.0.9): `src/xrpld/app/misc/detail/AmendmentTable.cpp`,
  `src/xrpld/app/tx/detail/Change.cpp`,
  `src/xrpld/rpc/handlers/Feature1.cpp`,
  `src/xrpld/app/misc/NetworkOPs.cpp`,
  `include/xrpl/protocol/SystemParameters.h`,
  `include/xrpl/protocol/detail/features.macro` — vendored verbatim
  in `evidence/pinned-sources/` (see `PINNED-SOURCES.md`).
- The emergency-stop assessment of the same tree (findings F-01–F-14,
  staged runbooks) is the base this pack extends; the agent automates
  its detect stage.
