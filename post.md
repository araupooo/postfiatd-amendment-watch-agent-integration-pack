# Watching an amendment go bad: a polling agent for postfiatd amendment votes

Pinned to postfiatd commit `0085a1ff885d6a446369cf73a4430f75af22be55`
(2026-10-10, 1.0.9). Every code claim cites a file and line in that
tree; the vendored copies are in `evidence/pinned-sources/`, verified
against the GitHub API blob by blob (32 files, 30 verified, 2 marked
API-unverified after the rate limit was hit — see
`PINNED-SOURCES.md`). This pack extends the emergency-stop runbooks
from the earlier assessment of the same tree: it does not repeat that
assessment, it automates its first stage — detection — and wires the
agent's alerts into the detect / halt / recover sequence.

## Short answer

A polling agent can see a bad amendment coming, with enough time to
stop it — but only if it watches the right signal, and only inside
the hold window.

- **The ledger `Amendments` object is the decision source.** It
  records majorities and the enabled set; the `feature` RPC's vote
  counts are only the node's last tally snapshot, and they are
  admin-only.
- **`server_info` is silent for a supported amendment.** Its
  amendment warnings fire only for unsupported majorities. An agent
  that waits for a warning will never see a supported amendment
  activate.
- **Per-validator votes are invisible to a JSON-RPC poller.** They
  exist only on the WebSocket `validations` stream. This agent does
  not use it, and says so — the gap is labelled UNTESTABLE, not
  papered over.
- **The veto window is real and measurable.** In the lab the agent
  raised WARN at the majority, ACT with 300 s of hold left, and the
  veto executed from the ACT alert's command prevented activation;
  the same procedure after the hold changed nothing.
- **The agent never issues a veto itself.** It emits the exact veto
  command JSON; the operator executes it. That separation is the
  whole point: the instrument watches, a human (or a runbook) acts.

The rest of this post is the evidence: the signals, the agent, the
live drills that measured each alert, and the runbook the alerts feed.

## 1. How amendment activation works in this tree

Amendments are named protocol changes registered in
`include/xrpl/protocol/detail/features.macro` (lines 35–150): 107
registered entries — 41 features, 50 fixes, 16 retired. Vote
defaults: 64 `DefaultYes`, 23 `DefaultNo`, 4 `Obsolete`. The two
PostFiat-specific entries, `PF_AccountExclusion` and
`PF_ValidatorVoteTracking`, are both `Supported::yes, DefaultNo`
(`features.macro:45-46`).

Activation, step by step:

1. **Voting.** On the ledger before each flag ledger (every 256th
   ledger, `Ledger.h:426`), validators attach their votes to their
   validations (`RCLConsensus.cpp:353-391,903-915`). Only trusted
   validators' votes count (`TrustedVotes`,
   `AmendmentTable.cpp:93`). A vote is an up-vote list: absence of
   an amendment means "not voting for it" — there is no explicit
   "vote down" encoding (`AmendmentTable.cpp:813-838`).
2. **Threshold.** The threshold in this tree is **67/100, strictly
   greater** (`SystemParameters.h:85`,
   `AmendmentTable.cpp:372-376`) — not the 80% that upstream
   documentation describes. With one trusted validation the
   comparison is `>=` instead (the single-validator exception,
   `AmendmentTable.cpp:368-371`). The effective bar for N = 1..7
   trusted validators is 1/1, 2/2, 3/3, 3/4, 4/5, 5/6, 5/7
   (`outputs/threshold_model.json`).
3. **Majority.** When support passes the threshold, `doVoting`
   (`AmendmentTable.cpp:847-942`) injects a `ttAMENDMENT`
   pseudo-transaction with `tfGotMajority`, and the ledger
   `Amendments` object records the majority with its close time
   (`Change.cpp:340-348`). `doVoting` runs when the previous ledger
   is a flag ledger, so the pseudo-transaction lands in the ledger
   built immediately after the flag ledger (verified live in every
   drill: majority recorded at ledger 257, the ledger after flag
   256). If support drops below threshold, a `tfLostMajority`
   pseudo-transaction clears it (`Change.cpp:325-338`).
4. **Hold.** The majority must hold for `amendment_majority_time`
   (default 2 weeks, `SystemParameters.h:88`; configurable per node
   via `[amendment_majority_time]`, minimum 15 minutes,
   `Config.cpp:872-899`). Expected activation = majority CloseTime
   + hold. All three amendment timestamps the agent sees are
   Ripple-epoch seconds (since 2000-01-01); Unix = Ripple +
   946684800 (`chrono.h:47-59`).
5. **Enable.** In the ledger built immediately after the first flag
   ledger after the hold expires, a no-flag pseudo-transaction adds
   the amendment to the ledger `Amendments` object and calls
   `AmendmentTable::enable()` (`Change.cpp:352-364`). The enable
   action additionally requires the local node's vote to still be
   up, and the majority to have survived the enabling flag round —
   a majority lost in that round enables nothing
   (`AmendmentTable.cpp:912-924`).
6. **Genesis.** On a fresh start (`--start`), the genesis ledger
   enables all supported, non-vetoed amendments
   (`Application.cpp:1769-1776`). A fresh standalone lab node starts
   with all `DefaultYes` amendments already enabled; only `DefaultNo`
   amendments are available as live drill subjects. The drill
   subject is `PF_ValidatorVoteTracking`
   (`Supported::yes, DefaultNo`).

## 2. The agent

`scripts/harness/agent.py` — pure Python 3 standard library
(`urllib`, `json`, `argparse`, `time`, `hashlib`), one subject, one
lab node, one poll loop. Every 5 s it reads three things from the
local admin port: the `feature` RPC (list form), `server_info`, and
the ledger `Amendments` object (`ledger_entry`, index
`7db0788c020f02780a673dc74757f23823fa3014c1866e72cc4cd8b226cd6ef4`).
The hold duration is an input parameter (`--hold-seconds`), because
no RPC exposes it.

### Alert levels

| Level | Fires when | Evidence attached |
| --- | --- | --- |
| INFO | First successful poll (baseline) | Full feature state, Amendments object, warnings |
| WATCH | Subject vote flipped up (`vetoed: false`), no majority yet | Feature state, Amendments object |
| WARN | Majority recorded | Majority CloseTime, expected activation, seconds remaining |
| ACT | Seconds remaining at or below the act threshold (default 300 s) | Veto command JSON, evidence bundle, timing calculation, verdict IN_WINDOW / TOO_LATE |
| CLEARED | Recorded majority gone after a veto; subject not enabled | The cleared majority's CloseTime |
| TOO_LATE | Subject enabled while a majority was recorded | Majority CloseTime seen, whether observed by the agent |

The agent declares majority ONLY from the ledger Amendments object,
cross-checked against the `feature` reply's `majority` field. The
`feature` vote counts (`count` / `validations` / `threshold`) are
recorded when the admin port provides them, but they are never the
decision: they are a snapshot of the last flag-ledger tally, not live
state. The agent also records `server_info` warnings (or their
absence) and `amendment_blocked` on every poll — for this supported
subject the warnings stay empty throughout, and that silence is
expected.

The veto command the agent emits is the exact admin RPC JSON:

```json
{"method": "feature", "params": [{"feature": "PF_ValidatorVoteTracking", "vetoed": true}]}
```

The agent never sends it. The operator (the drill runner, or a human
following `docs/runbook-agent.md`) executes it. A state file (JSON)
is rewritten after every poll, so a restart resumes alert numbering
and does not re-emit alerts already sent; the 13 unit tests in
`scripts/harness/test_agent.py` (canned RPC replies, no node) cover
the vote-up, majority, act-threshold boundary, cleared, too-late,
resume, malformed-reply, and poll-summary behaviours.

### The timing calculation

For a recorded majority with CloseTime C (Ripple seconds) and hold H:

```
expected_activation_unix = C + 946684800 + H
seconds_remaining = expected_activation_unix - now_unix
verdict = IN_WINDOW if seconds_remaining > 0 else TOO_LATE
```

Worked example from the threshold model: majority CloseTime
849135764 (2026-11-27T23:02:44Z), hold 900 s → expected activation
1795821464 Unix (2026-11-27T23:17:44Z). The agent must never
declare ENABLED from `now >= expected_activation` alone: activation
lands in the first flag ledger whose parent close time reaches the
expected time, and only if the majority still holds there. It
declares ENABLED only when the subject appears in the ledger
`Amendments` array.

## 3. What the agent cannot see

- **Per-validator votes.** No JSON-RPC method returns validations
  or their amendment votes. They are observable only over the
  WebSocket `validations` stream (`NetworkOPs.cpp:2406-2455`),
  which this agent does not use. Any design that assumes a
  JSON-RPC "get validations" call exists is wrong for this tree.
- **The node's internal trusted tally.** Admin-only, and only the
  last tally — never a live count.
- **Whether a majority is still held right now.** `majority`
  reports the ledger-recorded CloseTime; a lost majority shows up
  only after the next flag ledger.
- **The hold duration.** A config value, passed in as a parameter.
- **Multi-validator behaviour.** The lab is one standalone node;
  the single-validator `>=` exception is a lab artifact.
- **The 2-week default hold.** The lab compresses it to the
  15-minute floor; 2-week behaviour is extrapolated from the same
  code path.

Each of these is labelled UNTESTABLE in
`docs/claim-evidence-index.md` (U-01–U-07), with the exact reason.
Nothing in this pack infers them.

## 4. Live drill results

Drills ran against the reference build compiled from the pinned
commit. The binary is `postfiatd` 1.0.9,
`912ed6e460f67b0a1793a58d85acc996f97dfe64389ee0dcc6302083c5edf727`
(1,429,644,744 bytes), reporting the pinned commit. Drill subject:
`PF_ValidatorVoteTracking` (`Supported::yes`, `DefaultNo`). Each
scenario was executed twice on independent fresh states; runs are
compared on ledger sequences, hashes and final states, not on
wall-clock times. Full records: `drills/*/record.json` with the
unedited `rpc.log` and the agent's `alerts.jsonl`. Total wall time
for all eight drills is about 85 minutes.

### Vote-up

- **Run 1:** genesis vetoed → un-veto at ledger 2 → agent WATCH
  alert (alert_id 2). Final: `vetoed: false`, `enabled: false`.
- **Run 2:** same procedure, same outcome (WATCH alert_id 2).

### Majority recorded

- **Run 1:** vote-up → close past flag 256 → majority recorded at
  ledger 257 (close time 849194875, 1/1 validations, threshold 1) →
  agent WARN alert (alert_id 3) with expected activation 1795880575
  and seconds remaining 996 (the excess over the 900 s hold is
  the standalone ledger-clock skew, see §5).
- **Run 2:** same procedure, same outcome (majority close time
  849195063, expected activation 1795880763, WARN alert_id 3,
  seconds remaining 996).

### Veto in time

- **Run 1:** majority at ledger 257 (close time 849195253) → WARN →
  ACT (alert_id 4, verdict IN_WINDOW, seconds remaining 297
  at ACT) → veto executed from the ACT alert's command at
  ledger 257 → close past flag 512 → CLEARED alert (alert_id
  5). Final: `enabled: false`, majority absent. The veto
  inside the hold prevented activation.
- **Run 2:** same procedure, same outcome (majority close time
  849196303, ACT alert_id 4, seconds remaining 296 at ACT, veto at
  ledger 257, CLEARED alert_id 5).

### Veto too late

- **Run 1:** majority at ledger 257 (close time 849197353) → WARN →
  full 15-minute hold slept out → close past flag 512 → `enabled:
  true` at ledger 513 → TOO_LATE alert (alert_id 5) → veto
  executed anyway at ledger 513 → still `enabled: true` after
  3 further closes. The late veto changed nothing.
- **Run 2:** same procedure, same outcome (majority close time
  849200723, expected activation 1795886423, WARN alert_id 3,
  seconds remaining 996, TOO_LATE alert_id 5, veto at ledger 513,
  still `enabled: true` after 3 further closes).

### Unit tests (agent)

13 tests, 0 failures (`sh scripts/run_all.sh`): vote-up detection,
majority detection (including from the Amendments object alone),
act-threshold boundary (exactly at threshold emits ACT, threshold+1
is WARN only, one ACT per majority), cleared detection, too-late
detection (both hold-expired and enabled-after-majority), state-file
resume (no re-emission, alert IDs continue), malformed replies, and
per-poll summary lines.

## 5. Lab artifacts (recorded, not hidden)

**Ledger-clock skew.** In standalone mode each `ledger_accept`
stamps a close time of at least the previous close time + 1 s, so
during the rapid close loop to the first flag ledger the ledger
clock gains on the wall clock — about 0.4 s per close on this
machine (96–99 s measured across the completed majority drills:
96, 96, 99, 98, 98). The agent measures seconds remaining against the
wall clock, so a WARN alert's `seconds_remaining` can exceed the
900 s hold by the accumulated skew. The drill's sanity bound is
therefore `0 < remaining <= hold + 256` (one second per ledger in
a flag interval), and each majority drill records the measured skew
in a `warn_timing_skew` step. The first majority run caught this:
its assertion used the unadjusted bound (`remaining <= 900`) and
failed at 997; the bound was fixed and the run repeated. The
vote-up records are unaffected — they never call the majority
check — and were kept from the first run. On a live network,
ledger close times track wall time, and the agent's wall-clock
remaining is the operational quantity; the skew is a lab artifact.

**Conservative veto timing.** Because the ledger clock freezes
while no ledgers close, the agent's wall-clock ACT fires earlier
in ledger time than the threshold suggests: the veto is executed
with ledger-time margin to spare. The drills assert the outcome
(enabled false after an in-time veto, enabled true after a late
one), not the exact firing second.

## 6. Runbooks

- Agent wiring into detect / halt / recover:
  `docs/runbook-agent.md` (run the agent, read the alerts, execute
  the veto, confirm the halt, recover after a late veto)
- The staged runbooks this pack extends (emergency-stop pack):
  detect a bad amendment, halt an in-flight amendment, recover
  after a bad amendment. The agent automates the detect stage and
  emits the halt command; it does not replace the operator's
  judgement on whether the amendment is bad — that decision is
  outside this pack.

## 7. Reproduce it

```
sh scripts/run_all.sh            # unit tests + threshold model + digest check (stdlib only)
sh scripts/run_agent_drills.sh   # all 8 live drills (~100 min, needs the reference build)
sh scripts/verify_digests.sh     # SHA-256 verification against SHA256SUMS
sh scripts/clean_reproduce.sh    # fresh-copy reproduction, twice
```

The deterministic harness is pure Python 3 standard library, no
network, no package manager. Live drills need the reference build;
see `docs/methodology.md` for the lab topology and the drill
commands, and `scripts/harness/agent.py --help` for the agent's
options. Full SHA-256 digests of every shipped file: `SHA256SUMS`.
Fresh-clone byte comparison: `outputs/reproduction/COMPARISON.md`.
