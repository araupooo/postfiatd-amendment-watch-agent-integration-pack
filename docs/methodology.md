# Methodology

## Pinning

Every code claim in this pack is pinned to postfiatd commit
`0085a1ff885d6a446369cf73a4430f75af22be55` (2026-10-10, 1.0.9).
The pinned tree was verified three ways: local checkout HEAD, GitHub API
commit payload (message, author, parents, tree SHA
`78944f75f2156312289ee341e5d23a2fb34fba28`), and per-file blob size
against the GitHub API for 30 of the 32 vendored files (0 mismatches;
the other two hit the unauthenticated API rate limit and are marked as
such). See `PINNED-SOURCES.md` and
`evidence/pinned-tree-manifest.json`. All file:line citations below are
from that tree only, verified by `grep -n` / direct read on the local
checkout — never from a raw-file fetch.

A 38-hex string circulated with the earlier assessment is not a valid
SHA-1 and resolves nowhere; no claim in this pack is pinned to it.

## Signal inventory (what the agent can observe)

The research extension (`RESEARCH-EXT.md`, kept with the task record
outside the pack; the pack itself carries the inventory in
`docs/claim-evidence-index.md`) records the exact wire shape of every
signal the agent reads, with file:line citations:

- `feature` RPC, list and single-amendment forms
  (`Feature1.cpp:36-96`): per-amendment `supported` / `enabled` /
  `vetoed` / `count` / `validations` / `threshold` / `majority`. The
  vote-count fields are admin-only and are a snapshot of the last
  flag-ledger tally (`AmendmentTable.cpp:1019-1029`); `majority` is
  visible to any caller whenever a majority exists
  (`Feature1.cpp:60-65`). The single-amendment form attaches `majority`
  at the TOP level of the reply (`Feature1.cpp:93-95`), inside the
  per-amendment object in the list form — the agent's parser handles
  both placements.
- `server_info` amendment warnings (`NetworkOPs.cpp:2646-2682`):
  `warnRPC_AMENDMENT_BLOCKED` (1002, any role) and
  `warnRPC_UNSUPPORTED_MAJORITY` (1001, admin only). Both fire only for
  UNSUPPORTED amendments. A supported subject reaching majority produces
  no warning at all — the agent records the absence and treats it as
  expected, not as a missed signal.
- Ledger `Amendments` object (`ledger_entry`, index
  `7db0788c020f02780a673dc74757f23823fa3014c1866e72cc4cd8b226cd6ef4`,
  independently recomputed as `sha512Half(0x00 0x66)`):
  `Amendments` (enabled set) and `Majorities[]` (amendment ID +
  CloseTime). This object is the agent's decision source: it is the
  network's recorded state, where the `feature` vote counts are only
  the node's last tally snapshot.
- Validation vote attachment (`RCLConsensus.cpp:900-914`,
  `AmendmentTable.cpp:813-838`): validators attach their up-votes to
  validations on voting ledgers (flag seq − 1). Per-validator votes
  are observable only over the WebSocket `validations` stream
  (`NetworkOPs.cpp:2406-2455`, `Subscribe.cpp:157-160`); no JSON-RPC
  method returns them. This agent polls JSON-RPC only, so
  per-validator vote attribution is UNTESTABLE for it by design (see
  below).
- Threshold math (`AmendmentTable.cpp:326-376`,
  `SystemParameters.h:83-85`): post-fix threshold
  `max(1, floor(N * 67 / 100))`, strictly greater to pass (2+
  trusted validations); single-validator `>=` exception
  (`AmendmentTable.cpp:372-374`). The threshold model
  (`scripts/harness/threshold_model.py`,
  `outputs/threshold_model.json`) tabulates the effective bar for
  N = 1..7 trusted validators and is byte-identical on every run.

## The agent (`scripts/harness/agent.py`)

Stdlib only (`urllib`, `json`, `argparse`, `time`, `hashlib`). One
subject, one lab node, one poll loop:

- Every 5 s it reads `feature` (list form), `server_info`, and
  `ledger_entry` for the Amendments object from the local admin port.
  All three timestamps it sees are Ripple-epoch seconds (since
  2000-01-01); it adds 946684800 to get Unix seconds
  (`chrono.h:47-59`).
- It declares majority ONLY from the ledger Amendments object,
  cross-checked against the `feature` reply's `majority` field. The
  hold duration is an input parameter (`--hold-seconds`), because no
  RPC exposes it (`Config.cpp:872-899`); the lab uses the 15-minute
  floor (900 s). Expected activation = majority CloseTime + hold.
- Alert levels, each with the exact supporting evidence attached:
  INFO (baseline), WATCH (vote flipped up, no majority), WARN
  (majority recorded, with expected activation and seconds
  remaining), ACT (seconds remaining at or below the act threshold,
  default 300 s, carrying the veto command JSON, the evidence bundle,
  and the in-window timing calculation with verdict IN_WINDOW or
  TOO_LATE), CLEARED (recorded majority gone after a veto, not
  enabled), TOO_LATE (subject enabled while a majority was recorded).
- The agent NEVER issues a veto itself. It only emits the exact veto
  command JSON inside ACT alerts
  (`{"method": "feature", "params": [{"feature": "<subject>",
  "vetoed": true}]}`); the operator (the drill runner) executes it.
- A state file (JSON) is rewritten after every poll, so a restart
  resumes alert numbering and does not re-emit alerts already sent.
  The alert log is newline-delimited JSON with `poll` (one compact
  line per poll), `state_change`, `alert`, `error`, and `info` lines.
- Unit tests (`scripts/harness/test_agent.py`, 13 tests, canned RPC
  replies, no node) cover the vote-up, majority, act-threshold
  boundary, cleared, too-late, resume, malformed-reply, and
  poll-summary behaviours. They run in under a second.

## Live drills (MEASURED)

Drills run against the reference build compiled from the pinned commit
(`~/workspace/postfiatd-pin-0085a1f/build/postfiatd`, 1,429,644,744
bytes, sha256
`912ed6e460f67b0a1793a58d85acc996f97dfe64389ee0dcc6302083c5edf727`).
`scripts/harness/agent_drills.py` drives one standalone node per drill
(Topology A) and the agent as a subprocess against it, and records
every step unedited (`drills/<scenario>-run<N>/record.json` plus the
raw `rpc.log` and the agent's `alerts.jsonl`). Each scenario runs twice
on independent fresh states. Lab runtime directories live outside the
pack, under `<task-dir>/lab/`, and are never shipped.

Lab topology (Topology A): single standalone node
(`--standalone --start`), `[amendment_majority_time] 15 minutes`,
manual ledger closes via `ledger_accept`, RPC port 5005. The node
lists its own validation public key in `[validators]` — without it
the trusted set is empty and `doVoting` never runs, so no majority
can ever be recorded. A lone validator passes its own threshold
(single-validator `>=` exception, `AmendmentTable.cpp:372-374`), so
activation here proves the mechanism, not network-level majority
behaviour. Amendment pseudo-transactions land in the ledger built
*after* a flag ledger, so state must be read at flag+1, never at the
flag ledger itself (`lab.py: close_past_flag`).

Drill scenarios: vote-up (genesis vetoed → un-veto → WATCH),
majority (vote-up → close past flag → WARN), veto-in-time
(majority → WARN → ACT → veto executed → close past flag → CLEARED,
enabled false), veto-too-late (majority → WARN → sleep out the full
hold → close past flag → enabled true → TOO_LATE → veto executed
anyway → still enabled true). Wall-clock times are not deterministic
(ledger-close cadence, 15-minute hold), so runs are compared on ledger
sequences, hashes and final states, not on wall times. Total wall time
for all eight drills is about 85 minutes.

## Lab artifacts recorded as findings

Two behaviours of the standalone lab leaked into the drill records
and are recorded, not hidden:

1. **Ledger-clock skew.** In standalone mode each `ledger_accept`
   stamps a close time of at least the previous close time + 1 s, so
   during the rapid close loop to the first flag ledger the ledger
   clock gains on the wall clock (about 0.4 s per close on this
   machine; 96–99 s measured across the completed majority drills:
   96, 96, 99, 98, 98). The agent
   measures seconds remaining against the wall clock, so a WARN
   alert's `seconds_remaining` can exceed the 900 s hold by the
   accumulated skew. The drill's sanity bound is therefore
   `0 < remaining <= hold + 256` (one second per ledger in a flag
   interval), and each majority drill records the measured skew in a
   `warn_timing_skew` step. The skew is a lab artifact, not an agent
   error: on a live network, ledger close times track wall time, and
   the agent's wall-clock remaining is the operational quantity.
   The first majority drill run caught this (its assertion used the
   unadjusted bound and failed); the bound was fixed and the run
   repeated. The vote-up records are unaffected — they never call the
   majority check — and were kept from the first run.
2. **Veto timing is conservative.** Because the ledger clock freezes
   while no ledgers close, the agent's wall-clock ACT fires earlier
   in ledger time than the threshold suggests: the veto is executed
   with ledger-time margin to spare. The drills assert the outcome
   (enabled false after an in-time veto, enabled true after a late
   one), not the exact firing second.

## Label discipline

- **MEASURED**: executed on the reference build (live drills, unit
  tests, threshold model outputs).
- **SIMULATED**: the threshold model — it executes the activation
  rules as written, not the node.
- **UNTESTABLE**: no control exists, or the signal cannot be observed
  from this agent's position. Never inferred:
  - Per-validator vote attribution over JSON-RPC (no such method
    exists; observable only over the WebSocket `validations` stream,
    which this agent does not use).
  - The node's internal trusted tally (`count` / `validations` /
    `threshold` are admin-only snapshots of the last tally; a
    non-admin poller cannot see them at all).
  - Whether a remote validator's vote was counted as trusted by this
    node (evaluated inside `TrustedVotes::recordVotes`).
  - Whether a majority is still held by validators right now
    (`majority` only reports the ledger-recorded CloseTime; a lost
    majority shows up only after the next flag ledger).
  - The hold duration via RPC (it is a node config value, passed in
    as a parameter).
  - Any behaviour of a multi-validator network from a single-node lab
    (the single-validator `>=` exception is a lab artifact).

## Limitations

- One subject only: `PF_ValidatorVoteTracking` (DefaultNo, so it
  starts unvoted and unenabled on a fresh node; its ID
  `213d9785ef1c34bc0f99bf190299b814ae0563e047dc457c9cb53b6fc02d4b70`
  is `sha512Half` of the name, verified live against the `feature`
  RPC in every drill). The agent accepts any subject by name or ID,
  but only this one was drilled.
- The agent polls JSON-RPC only. The WebSocket `validations` stream
  (the only per-validator vote channel) and the `ledger_closed`
  stream (the recommended poll trigger on a live network) are
  documented in the research and in `docs/runbook-agent.md`, but not
  implemented — a deliberate scope line for this pack, recorded as
  UNTESTABLE rather than silently assumed.
- The lab is a single standalone node on network ID 0. The earlier
  pack showed `ValidatorVote` pseudo-transactions are rejected at
  preflight on networks with ID ≤ 1024; that finding is inherited,
  not re-proven here (the agent does not depend on that signal).
- Drill wall times depend on machine speed and ledger-close cadence;
  only ledger sequences, hashes and final states are comparable
  across runs.
