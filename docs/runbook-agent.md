# Runbook: amendment-watch agent — detect / halt / recover

How the agent in this pack wires into the staged detect / halt /
recover sequence from the emergency-stop pack. All file:line citations
are pinned to commit `0085a1ff885d6a446369cf73a4430f75af22be55`.

## Run the agent

```sh
python3 scripts/harness/agent.py --rpc-port 5005 \
    --subject PF_ValidatorVoteTracking \
    --hold-seconds 900 --poll-seconds 5 \
    --alert-log alerts.jsonl --state-file agent-state.json \
    --act-threshold-seconds 300
```

- `--hold-seconds` must match the node's `[amendment_majority_time]`
  (default 2 weeks, floor 15 minutes; `SystemParameters.h:88`,
  `Config.cpp:872-899`). No RPC exposes it — pass it in. A wrong
  value shifts every expected-activation calculation by the error.
- `--act-threshold-seconds` (default 300) is how early the ACT alert
  fires before the expected activation. Smaller means later, riskier
  action; larger means earlier, noisier action.
- The agent polls the local admin port every 5 s: `feature`,
  `server_info`, and the ledger `Amendments` object. It never writes
  to the node. It never issues a veto itself.
- The alert log is newline-delimited JSON. Watch it with
  `tail -f alerts.jsonl` and filter `"type": "alert"`.

## Detect — what each alert means

| Alert | Meaning | Evidence attached |
| --- | --- | --- |
| INFO | Baseline state on first successful poll | Full feature state, Amendments object, warnings |
| WATCH | Subject vote flipped up (`vetoed: false`), no majority yet | Feature state, Amendments object |
| WARN | Majority recorded | `majority` CloseTime, expected activation (CloseTime + hold), seconds remaining |
| ACT | Veto window closing (seconds remaining at or below the act threshold) | Veto command JSON, evidence bundle, timing calculation with verdict IN_WINDOW / TOO_LATE |
| CLEARED | Recorded majority gone after a veto; subject not enabled | The cleared majority's CloseTime |
| TOO_LATE | Subject enabled while a majority was recorded | Majority CloseTime seen, whether observed by the agent |

Cross-check any alert by hand before acting on it:

```sh
# feature RPC: supported / enabled / vetoed / vote counts / majority
curl -s -X POST http://127.0.0.1:5005/ -d \
  '{"method":"feature","params":[{"feature":"PF_ValidatorVoteTracking"}]}'
# ledger Amendments object (Majorities[] + enabled set)
curl -s -X POST http://127.0.0.1:5005/ -d \
  '{"method":"ledger_entry","params":[{"index":"7db0788c020f02780a673dc74757f23823fa3014c1866e72cc4cd8b226cd6ef4","ledger_index":"validated"}]}'
# server_info warnings (unsupported majorities only — expect none
# for a supported subject)
curl -s -X POST http://127.0.0.1:5005/ -d \
  '{"method":"server_info","params":[{}]}'
```

The agent declares majority ONLY from the ledger Amendments object,
never from a vote count. If the `feature` reply's `majority` and the
ledger object's `Majorities[]` disagree, trust the ledger object and
treat the disagreement as a diagnostic, not as a decision input.

## Halt — act on an ACT alert

1. Read the ACT alert's `timing` block. `verdict: IN_WINDOW` means
   `seconds_remaining > 0`: the veto can still land. `verdict:
   TOO_LATE` means the hold already expired in wall-clock terms —
   go to Recover, not this section.
2. Execute the veto command from the alert, exactly as emitted:

```sh
curl -s -X POST http://127.0.0.1:5005/ -d \
  '{"method":"feature","params":[{"feature":"PF_ValidatorVoteTracking","vetoed":true}]}'
```

   The command flips only this node's vote. A veto affects only the
   node it is issued on: stopping an amendment needs trusted support
   to drop below 67% before the hold expires — a multi-operator
   action, not a single command. Alert the other operators with the
   alert's evidence bundle (majority CloseTime, validated ledger,
   feature state, Amendments-object entry).
3. Confirm the halt: close ledgers past the next flag ledger and
   re-read the subject. Success is `enabled: false` and the `majority`
   field absent — the agent emits CLEARED when it sees this. If the
   subject is `enabled: true` instead, the veto was too late; go to
   Recover.
4. Verify the vote actually stuck: the durable record is the
   `FeatureVotes` table in `wallet.db`, not the config. After the
   first start, `[amendments]` / `[veto_amendments]` in the config are
   ignored in favour of that table (`AmendmentTable.cpp:587-627`) —
   editing the config and restarting does nothing. The `feature` RPC
   is the effective control.

## Recover — act on a TOO_LATE alert

The window is closed: the amendment is enabled, and no veto, config
change, or restart can disable it (`AmendmentState.enabled` is a
one-way switch, `AmendmentTable.cpp:292-306`). The recover paths are
the ones in the emergency-stop pack's recover runbook, in order:

1. **Pre-activation veto** — no longer available; this is the path
   the agent exists to make unnecessary.
2. **Upgrade** — if the amendment is unsupported by this build, the
   node blocks itself at activation (`server_info` warning 1002).
   Upgrade the build before the network moves on without it.
3. **Superseding amendment** — new code, a new vote, the same 67% /
   hold path; the old amendment stays enabled throughout. Design
   only in the earlier pack; no in-tree amendment pair demonstrates
   a supersede.

## What the agent cannot do (UNTESTABLE — never inferred)

- Attribute votes to individual validators over JSON-RPC. The
  `feature` RPC reports aggregate counts only. Per-validator votes
  exist only on the WebSocket `validations` stream
  (`NetworkOPs.cpp:2406-2455`), which this agent does not use.
- See the node's internal trusted tally. `count` / `validations` /
  `threshold` are admin-only snapshots of the last flag-ledger
  tally; a non-admin poller cannot see them at all.
- Tell whether a majority is still held by validators right now.
  `majority` reports the ledger-recorded CloseTime; a lost majority
  shows up only after the next flag ledger clears the ledger entry.
- Read the hold duration from the node. It is a config value, passed
  in as `--hold-seconds`. If the node's config changes and the
  agent's parameter does not, every timing calculation is wrong by
  the difference.
- Stop an amendment on the network by itself. One node's veto is one
  node's vote. The agent is an early-warning instrument and a veto
  command emitter, not a circuit breaker.
