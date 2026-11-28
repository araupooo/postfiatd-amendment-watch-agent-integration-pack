#!/usr/bin/env python3
"""67% threshold table and hold/flag timing table for the pinned tree.

Implements the activation rules exactly as written in postfiatd at
commit 0085a1ff885d6a446369cf73a4430f75af22be55:

* Post-fix threshold (fixAmendmentMajorityCalc, DefaultYes, enabled
  from genesis): threshold = max(1, floor(N * 67 / 100)); an amendment
  passes when yes-votes are STRICTLY GREATER than the threshold,
  except for a single trusted validator, where >= applies
  (src/xrpld/app/misc/detail/AmendmentTable.cpp:326-376; the
  single-validator >= exception is at lines 372-374).
* Hold: default 2 weeks, floor 15 minutes, configurable per node via
  [amendment_majority_time] (include/xrpl/protocol/SystemParameters.h:88;
  src/xrpld/core/detail/Config.cpp:872-899).
* Flag ledgers every 256 ledgers; voting pseudo-transactions land in
  flag+1 (src/xrpld/app/ledger/Ledger.h:426;
  src/xrpld/app/consensus/RCLConsensus.cpp:353-391).
* Majority CloseTime + hold = expected activation time
  (src/xrpld/app/misc/detail/AmendmentTable.cpp:988).
* CloseTime values are Ripple-epoch seconds (seconds since
  2000-01-01T00:00:00Z); add 946684800 to get Unix seconds.

Deterministic: fixed inputs only, no wall-clock time, no randomness,
no network. Output is byte-identical on every run (sorted keys,
indent 2).

Writes pack/outputs/threshold_model.json.
"""
import json
import os

PACK = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OUT = os.path.join(PACK, "outputs", "threshold_model.json")

PIN = "0085a1ff885d6a446369cf73a4430f75af22be55"
SUBJECT = "PF_ValidatorVoteTracking"
FLAG_INTERVAL = 256
HOLD_FLOOR_SECONDS = 15 * 60
HOLD_DEFAULT_SECONDS = 14 * 24 * 60 * 60  # 2 weeks
RIPPLE_EPOCH_OFFSET = 946684800


def threshold(n_trusted):
    """Post-fix threshold value (AmendmentTable.cpp:326-341)."""
    return max(1, (n_trusted * 67) // 100)


def passes(votes_yes, n_trusted):
    """AmendmentSet::passes, post-fix: strictly greater, except N==1
    where >= applies (AmendmentTable.cpp:372-376)."""
    t = threshold(n_trusted)
    if n_trusted == 1:
        return votes_yes >= t
    return votes_yes > t


def minimum_yes_votes(n_trusted):
    """Smallest yes-vote count that passes for N trusted validators."""
    for votes in range(0, n_trusted + 1):
        if passes(votes, n_trusted):
            return votes
    return None  # unreachable: all-yes always passes


def build():
    table = []
    for n in range(1, 8):
        t = threshold(n)
        minimum = minimum_yes_votes(n)
        table.append({
            "n_trusted_validators": n,
            "threshold_floor_n_times_67_over_100": t,
            "minimum_yes_votes": minimum,
            "minimum_yes_votes_fraction": "%d/%d" % (minimum, n),
            "comparison": ">=" if n == 1 else ">",
            "rule": "votes_yes %s threshold (%d)"
                    % (">=" if n == 1 else ">", t),
        })
    # Worked example: the majority CloseTime observed for the drill
    # subject at ledger 257 in the prior lab run (recorded value,
    # reused here as a fixed arithmetic example only).
    example_close_ripple = 849135764
    example_close_unix = example_close_ripple + RIPPLE_EPOCH_OFFSET
    model = {
        "pin": PIN,
        "subject": SUBJECT,
        "threshold_67pct": {
            "post_fix_rule": "threshold = max(1, floor(N * 67 / 100)); "
                             "passes when yes-votes are strictly greater "
                             "than threshold, except N == 1 where >= "
                             "applies (AmendmentTable.cpp:326-376)",
            "pre_fix_rule": "threshold = max(1, floor(N * 204 / 256)); "
                            "passes when yes-votes >= threshold "
                            "(AmendmentTable.cpp:367-371); not the live "
                            "rule in a fresh lab genesis (fix is "
                            "DefaultYes)",
            "table": table,
        },
        "hold_flag_timing": {
            "flag_interval_ledgers": FLAG_INTERVAL,
            "pseudo_transaction_landing": "flag ledger + 1",
            "hold_floor_seconds": HOLD_FLOOR_SECONDS,
            "hold_floor": "15 minutes",
            "hold_default_seconds": HOLD_DEFAULT_SECONDS,
            "hold_default": "2 weeks",
            "expected_activation": "majority CloseTime (Ripple seconds) "
                                   "+ hold_seconds, converted to Unix "
                                   "by adding 946684800",
            "ripple_epoch_offset_seconds": RIPPLE_EPOCH_OFFSET,
            "worked_example": {
                "majority_close_time_ripple": example_close_ripple,
                "majority_close_time_unix": example_close_unix,
                "majority_close_time_iso": "2026-11-27T23:02:44+00:00",
                "hold_seconds": HOLD_FLOOR_SECONDS,
                "expected_activation_unix":
                    example_close_unix + HOLD_FLOOR_SECONDS,
                "expected_activation_iso": "2026-11-27T23:17:44+00:00",
                "arithmetic": "%d + %d = %d"
                              % (example_close_unix, HOLD_FLOOR_SECONDS,
                                 example_close_unix + HOLD_FLOOR_SECONDS),
            },
        },
        "notes": [
            "Per-validator vote attribution from a poller is "
            "UNTESTABLE: the feature RPC reports only aggregate counts "
            "(count / threshold / validations), never which validator "
            "voted which way.",
            "A single standalone validator passes its own threshold "
            "(N == 1, minimum 1 yes-vote); that is a lab artifact, not "
            "network behaviour.",
            "The 15-minute hold floor is the lab compression of the "
            "2-week default; the 2-week behaviour is extrapolated from "
            "the same code path.",
        ],
    }
    return model


def main():
    model = build()
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(model, fh, indent=2, sort_keys=True)
        fh.write("\n")
    print("threshold model written to %s" % OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
