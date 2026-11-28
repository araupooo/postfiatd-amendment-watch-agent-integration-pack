# Claim-evidence index

Every substantive claim in this pack, its label, and where the evidence
lives. Primary source citations are pinned to commit
`0085a1ff885d6a446369cf73a4430f75af22be55`.

Labels: **MEASURED** (executed on the reference build, or verified
against the vendored pinned sources), **SIMULATED** (model, no live
execution), **UNTESTABLE** (no control exists / cannot be observed
from this agent's position).

## Agent signal claims (MEASURED — from the vendored sources)

| # | Claim | Evidence |
| --- | --- | --- |
| A-01 | `feature` list form returns per-amendment `supported` / `enabled` / `vetoed` / `count` / `validations` / `threshold` / `majority`; the vote-count fields are admin-only and a snapshot of the last flag-ledger tally; `majority` is visible to any caller whenever a majority exists | `Feature1.cpp:57-69`, `AmendmentTable.cpp:999-1032`, `Feature_test.cpp:299-302,480-498` |
| A-02 | Single-amendment `feature` form attaches `majority` at the TOP level of the reply, not inside the per-amendment object (asymmetric with the list form); unknown name/ID returns `rpcBAD_FEATURE`; veto form is admin-only | `Feature1.cpp:78-96` |
| A-03 | `server_info` carries two amendment warnings: `warnRPC_AMENDMENT_BLOCKED` (1002, any role) and `warnRPC_UNSUPPORTED_MAJORITY` (1001, admin only, with optional `expected_date` / `expected_date_UTC`) | `NetworkOPs.cpp:2646-2682`, `ErrorCodes.h:173-174`, `jss.h:275-276` |
| A-04 | A SUPPORTED amendment reaching majority produces NO `server_info` warning (the warning path is gated on support in two places); the agent records the absence as expected | `AmendmentTable.cpp:979-984`, `Change.cpp:366-371`, `LedgerMaster.cpp:311-317` |
| A-05 | The ledger Amendments object lives at fixed index `7db0788c020f02780a673dc74757f23823fa3014c1866e72cc4cd8b226cd6ef4` = `sha512Half(uint16('f'))`, independently recomputed | `Indexes.cpp:75,111-116,216-220`, `ledger_entries.macro:203` |
| A-06 | `ledger_entry` for that index returns the object under `node` with `Amendments` (enabled IDs), `Majorities[]` (`Amendment` + `CloseTime`, both required), `PreviousTxnID` / `PreviousTxnLgrSeq` | `LedgerEntry.cpp:879-884`, `ledger_entries.macro:203-208`, `InnerObjectFormats.cpp:47-52`, `View.cpp:1000-1037` |
| A-07 | `tfGotMajority` appends a `Majority` entry with CloseTime = the parent ledger's close time; `tfLostMajority` drops it (removing the field if the array empties); no flag + hold expiry appends the amendment to `Amendments` and enables it; both flags at once is `temINVALID_FLAG` | `Change.cpp:286-380` |
| A-08 | All amendment timestamps are NetClock seconds since 2000-01-01 (Ripple epoch); Unix = Ripple + 946684800 | `chrono.h:47-59` |
| A-09 | Validators attach up-votes to validations on voting ledgers (flag seq − 1); per-validator votes are observable ONLY over the WebSocket `validations` stream (no admin role needed for the stream), never over JSON-RPC | `RCLConsensus.cpp:900-914`, `AmendmentTable.cpp:813-838`, `NetworkOPs.cpp:2406-2455,2611,2630`, `Subscribe.cpp:157-160` |
| A-10 | Post-fix threshold is `max(1, floor(N * 67 / 100))`, passing requires strictly greater (2+ trusted validations); single-validator `>=` exception; pre-fix `204/256` with `>=` | `AmendmentTable.cpp:326-376`, `SystemParameters.h:83-85` |
| A-11 | Trusted votes expire 24 h after last sighting; a silent validator drops out of both numerator and denominator after expiry | `AmendmentTable.cpp:172-174,230-283` |
| A-12 | Default majority hold is 2 weeks; per-node override via `[amendment_majority_time]`, values below 15 minutes rejected | `SystemParameters.h:88`, `Config.cpp:872-899`, `Config.h:248`, `ConfigSections.h:46` |
| A-13 | Flag ledgers every 256 ledgers; voting ledger is flag seq − 1; amendment pseudo-transactions land in flag+1, so state must be read at flag+1, never at the flag ledger itself | `Ledger.h:426`, `Ledger.cpp:970-977`, `AmendmentTable.h:148-190`, `RCLConsensus.cpp:353-376` |
| A-14 | `validator_votes` RPC is NOT an amendment-vote signal: it returns only `{"vote_count": N}` counting recorded `ValidatorVote` pseudo-transactions for one validator | `ValidatorVotes.cpp`, `Handler.cpp:194` |
| A-15 | `PF_ValidatorVoteTracking` is `Supported::yes, DefaultNo` (`features.macro:46`); its ID `213d9785ef1c34bc0f99bf190299b814ae0563e047dc457c9cb53b6fc02d4b70` is `sha512Half` of the name; activation produces `ttVALIDATOR_VOTE` pseudo-transactions (one per trusted validator per ledger), readable via `validator_votes` with a one-ledger lag | `Feature.cpp:250-266`, `ValidatorVoteTracker.cpp:48-130,160-162`, `RCLValidations.cpp:193-222`, `Change.cpp:97-101,176-185,552+` |
| A-16 | The agent declares majority ONLY from the ledger Amendments object, cross-checked against `feature.majority`; the hold is an input parameter because no RPC exposes it | `scripts/harness/agent.py` (`poll_once`, `_evidence`), `docs/methodology.md` |
| A-17 | The agent NEVER issues a veto itself; it only emits the exact veto command JSON inside ACT alerts for the operator to execute | `scripts/harness/agent.py` (`_veto_command`, `_evaluate`) |
| A-18 | `amendment_blocked` appears as a top-level boolean in `server_info` only when true; absent (not `false`) otherwise | `NetworkOPs.cpp:2811-2812` |

## Model claims (SIMULATED)

| # | Claim | Evidence |
| --- | --- | --- |
| M-01 | Threshold table for N = 1..7 trusted validators: 1/1, 2/2, 3/3, 3/4, 4/5, 5/6, 5/7 minimum yes-votes (strictly greater than `floor(N*67/100)`, except N = 1 where `>=` applies) | `outputs/threshold_model.json` (`threshold_67pct.table`) |
| M-02 | Expected activation = majority CloseTime (Ripple seconds) + hold; worked example: 849135764 + 900 = 1795821464 Unix (2026-11-27T23:17:44Z); pseudo-transactions land in flag ledger + 1 | `outputs/threshold_model.json` (`hold_flag_timing`) |
| M-03 | Activation requires the majority to still hold at the enabling flag ledger: the lost-majority branch runs before the enable branch, so a majority lost in the expiry round enables nothing | `AmendmentTable.cpp:912-924` |

## Live drill claims (MEASURED — from the drill records)

| # | Claim | Evidence |
| --- | --- | --- |
| D-01 | vote-up run 1: genesis vetoed → un-veto → agent WATCH alert observed (alert_id 2), final `vetoed: false`, `enabled: false` | `drills/vote-up-run1/record.json`, `drills/vote-up-run1/alerts.jsonl` |
| D-02 | vote-up run 2: same procedure, same outcome (WATCH alert_id 2) | `drills/vote-up-run2/record.json`, `drills/vote-up-run2/alerts.jsonl` |
| D-03 | majority run 1: vote-up → close past flag 256 → majority recorded at ledger 257 (CloseTime 849194875, 1/1 validations, threshold 1) → agent WARN alert (alert_id 3), expected activation 1795880575, seconds remaining 996, ledger-clock skew 96 s | `drills/majority-run1/record.json` |
| D-04 | majority run 2: same procedure, same outcome (CloseTime 849195063, expected activation 1795880763, WARN alert_id 3, seconds remaining 996, skew 96 s) | `drills/majority-run2/record.json` |
| D-05 | veto-in-time run 1: majority (CloseTime 849195253) → WARN → ACT (alert_id 4, verdict IN_WINDOW, seconds remaining 297) → veto executed from the ACT alert's command at ledger 257 → close past flag 512 → CLEARED alert (alert_id 5), final `enabled: false`, majority absent | `drills/veto-in-time-run1/record.json` |
| D-06 | veto-in-time run 2: same procedure, same outcome (CloseTime 849196303, ACT alert_id 4, seconds remaining 296 at ACT, veto at ledger 257, CLEARED alert_id 5) | `drills/veto-in-time-run2/record.json` |
| D-07 | veto-too-late run 1: majority (CloseTime 849197353) → WARN → full 15-minute hold slept out → close past flag 512 → `enabled: true` at ledger 513 → TOO_LATE alert (alert_id 5) → veto executed anyway at ledger 513 → still `enabled: true` after 3 further closes | `drills/veto-too-late-run1/record.json` |
| D-08 | veto-too-late run 2: same procedure, same outcome (CloseTime 849200723, expected activation 1795886423, WARN alert_id 3, seconds remaining 996, skew 96 s, TOO_LATE alert_id 5, veto at ledger 513, still `enabled: true` after 3 further closes) | `drills/veto-too-late-run2/record.json` |

Drill claims D-01–D-08 are filled in from their records and verified.
The first veto-too-late run 2 attempt was interrupted by a VM reboot
at 23:45 WIB on 28 Nov 2026 — the interrupted partial record is
preserved outside the pack, and the run was repeated from scratch and
passed (wall 1269.1 s). Each drill record carries the full SHA-256
values, ledger sequences and hashes, and verbatim alerts; nothing was
edited after the fact.

## UNTESTABLE claims (never inferred)

| # | Claim | Why it cannot be executed / observed here |
| --- | --- | --- |
| U-01 | Per-validator vote attribution from a JSON-RPC poller | No JSON-RPC method returns validations or their votes (`consensus_info` exposes consensus state, not votes; `validation_create` creates the node's own validation). Observable only over the WebSocket `validations` stream, which this agent does not use. |
| U-02 | The node's internal trusted tally | `count` / `validations` / `threshold` are admin-only snapshots of the last flag-ledger tally; a non-admin poller cannot see them at all. |
| U-03 | Whether a remote validator's vote was counted as trusted by this node | Trust is evaluated inside `TrustedVotes::recordVotes` / `getVotes` against the node's validator list and the 24 h expiry; the agent can only replicate the tally from the WS stream plus its own UNL. |
| U-04 | Whether a majority is still held by validators right now | `majority` only reports the ledger-recorded CloseTime; a lost majority shows up only after the next flag ledger clears the ledger entry. |
| U-05 | The hold duration via RPC | It is a node config value (`[amendment_majority_time]`); the agent takes it as an input parameter. |
| U-06 | Multi-validator network behaviour from a single-node lab | The single-validator `>=` exception is a lab artifact; activation here proves the mechanism, not network-level majority behaviour. |
| U-07 | The 2-week default hold behaviour from a 15-minute lab hold | The lab compresses the default to the 15-minute floor; the 2-week behaviour is extrapolated from the same code path, not executed. |
