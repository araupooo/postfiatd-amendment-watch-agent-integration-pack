#!/usr/bin/env python3
"""Amendment-watch agent for a postfiatd lab node.

Polls a local node (feature RPC, server_info, ledger Amendments object)
and tracks one amendment subject through its vote / majority / hold /
activation lifecycle, emitting alerts with the exact evidence behind
each one. Stdlib only (urllib, json, argparse, time, hashlib).

Pinned tree: postfiatd at commit
0085a1ff885d6a446369cf73a4430f75af22be55.

Signals (all citations from that tree):
  * feature RPC lists amendments with supported / enabled / vetoed /
    majority (unix-ripple CloseTime) and vote counts
    (src/xrpld/rpc/handlers/Feature1.cpp:47,78-86).
  * server_info carries amendment warnings, but only for UNSUPPORTED
    majorities (warnRPC_UNSUPPORTED_MAJORITY, expected_date =
    majority time + hold); a supported subject produces no warning
    (src/xrpld/app/misc/NetworkOPs.cpp:2647-2673).
  * ledger Amendments object, index
    7db0788c020f02780a673dc74757f23823fa3014c1866e72cc4cd8b226cd6ef4,
    lists enabled amendments and Majorities entries with CloseTime
    (src/libxrpl/ledger/View.cpp:1000-1037).
  * Activation needs strictly more than 67% of trusted validations
    held for the full hold (default 2 weeks, floor 15 minutes)
    (src/xrpld/app/misc/detail/AmendmentTable.cpp:326-376,372-376;
    include/xrpl/protocol/SystemParameters.h:88).
  * Flag ledgers fall every 256 ledgers; pseudo-transactions land in
    flag+1 (src/xrpld/app/ledger/Ledger.h:426;
    src/xrpld/app/consensus/RCLConsensus.cpp:353-391).
  * Majority CloseTime + hold = expected activation time
    (src/xrpld/app/misc/detail/AmendmentTable.cpp:988).

CloseTime values are Ripple-epoch seconds (seconds since
2000-01-01T00:00:00Z); add 946684800 to get Unix seconds.

The agent NEVER issues a veto itself. It only emits the exact veto
command JSON inside ACT alerts; the operator (drill runner) executes
it. Per-validator vote attribution is UNTESTABLE from a poller: the
feature RPC reports only aggregate counts (count / threshold /
validations), never which validator voted which way.

Alert levels:
  INFO     baseline state observed on first successful poll.
  WATCH    subject vote flipped up (vetoed false), no majority yet.
  WARN     majority recorded; expected activation time + seconds
           remaining are included.
  ACT      majority recorded and seconds_remaining <= act threshold;
           carries the veto command, the evidence bundle, and the
           in-window veto timing calculation (verdict IN_WINDOW or
           TOO_LATE).
  CLEARED  a recorded majority disappeared after a veto (majority
           field absent, enabled false).
  TOO_LATE the subject enabled while a majority was recorded (the
           veto window expired).

The alert log is newline-delimited JSON. Line types:
  poll          per-poll summary (seq, subject vetoed/enabled/
                majority-present) — compact, one line per poll.
  state_change  full previous/current snapshot when the tracked
                state changes.
  alert         one alert (alert_id, level, evidence).
  error         RPC failure; polling continues, the agent does not
                crash.
  info          resume / lifecycle note (no alert_id).

A state file (JSON) is rewritten after every poll so a restart
resumes alert numbering and does not re-emit alerts already sent.

Usage:
  python3 agent.py --rpc-port 5005 --subject PF_ValidatorVoteTracking \\
      --hold-seconds 900 --poll-seconds 5 \\
      --alert-log alerts.jsonl --state-file agent-state.json \\
      [--act-threshold-seconds 300] [--run-seconds N]
"""
import argparse
import json
import os
import signal
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

PIN = "0085a1ff885d6a446369cf73a4430f75af22be55"
# Ledger Amendments object index: sha512-half of uint16('f').
AMENDMENTS_INDEX = "7db0788c020f02780a673dc74757f23823fa3014c1866e72cc4cd8b226cd6ef4"
RIPPLE_EPOCH_OFFSET = 946684800  # seconds between 1970-01-01 and 2000-01-01
FLAG_INTERVAL = 256
LEVELS = ("INFO", "WATCH", "WARN", "ACT", "CLEARED", "TOO_LATE")


def ripple_to_unix(ripple_seconds):
    return int(ripple_seconds) + RIPPLE_EPOCH_OFFSET


def iso_unix(unix_seconds):
    return datetime.fromtimestamp(unix_seconds, tz=timezone.utc).isoformat()


def rpc_call(port, method, params=None, timeout=30):
    """One JSON-RPC call. Returns the parsed reply dict; on transport
    failure returns {"error": ...} instead of raising, so the caller
    can log the failure and keep polling."""
    body = json.dumps({"method": method, "params": [params or {}]}).encode()
    req = urllib.request.Request("http://127.0.0.1:%d/" % port, data=body,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as exc:
        return {"error": "HTTP %d" % exc.code,
                "body": exc.read().decode("utf-8", "replace")[:500]}
    except Exception as exc:  # connection refused, timeout, ...
        return {"error": type(exc).__name__, "detail": str(exc)[:300]}


def majority_entry_for(node, subject_id):
    """The Majorities entry for the subject inside a ledger Amendments
    object node, or None. Entry shape (observed live):
    {"Majority": {"Amendment": "<64-hex id>", "CloseTime": <ripple s>}}."""
    if not isinstance(node, dict):
        return None
    for entry in node.get("Majorities", []) or []:
        majority = entry.get("Majority", {}) if isinstance(entry, dict) else {}
        amendment = majority.get("Amendment")
        if isinstance(amendment, str) and subject_id is not None \
                and amendment.upper() == subject_id.upper():
            return entry
    return None


class AmendmentWatchAgent:
    """Poll loop + state machine for one amendment subject."""

    def __init__(self, rpc_port, subject, hold_seconds, poll_seconds,
                 act_threshold_seconds, alert_log_path, state_file_path,
                 clock=None):
        self.rpc_port = rpc_port
        self.subject = subject
        self.hold_seconds = hold_seconds
        self.poll_seconds = poll_seconds
        self.act_threshold_seconds = act_threshold_seconds
        self.alert_log_path = alert_log_path
        self.state_file_path = state_file_path
        self.clock = clock or time.time
        self.stop_requested = False
        self.level = "INFO"
        self.last_alert_id = 0
        self.last_snapshot = None
        self.last_validated = {"seq": None, "hash": None}
        # Per-episode emission flags (keyed by majority CloseTime where
        # relevant); persisted in the state file so a restart resumes
        # without re-emitting.
        self.emitted = {"watch": False,
                        "warn_close_time": None,
                        "act_close_time": None,
                        "cleared": False,
                        "too_late": False}
        self.majority_seen = None  # CloseTime (ripple s) of last majority
        self.rpc_errors = 0
        self._load_state()
        self._open_log()

    # -- persistence ----------------------------------------------------

    def _open_log(self):
        directory = os.path.dirname(os.path.abspath(self.alert_log_path))
        os.makedirs(directory, exist_ok=True)
        self._log_fh = open(self.alert_log_path, "a", encoding="utf-8")

    def _load_state(self):
        try:
            with open(self.state_file_path, encoding="utf-8") as fh:
                state = json.load(fh)
        except (OSError, ValueError):
            return
        if not isinstance(state, dict) or state.get("subject") != self.subject:
            return
        self.level = state.get("level", self.level)
        self.last_alert_id = int(state.get("last_alert_id", 0))
        self.last_snapshot = state.get("last_snapshot")
        self.last_validated = state.get("last_validated_ledger",
                                        self.last_validated)
        emitted = state.get("emitted")
        if isinstance(emitted, dict):
            self.emitted.update(emitted)
        majority_seen = state.get("majority_seen_close_time_ripple")
        if isinstance(majority_seen, int):
            self.majority_seen = majority_seen
        self.rpc_errors = int(state.get("rpc_errors", 0))

    def _write_state(self, snapshot):
        state = {
            "pin": PIN,
            "subject": self.subject,
            "level": self.level,
            "last_alert_id": self.last_alert_id,
            "last_poll_unix": int(self.clock()),
            "last_poll_iso": iso_unix(int(self.clock())),
            "last_validated_ledger": self.last_validated,
            "last_snapshot": snapshot,
            "last_feature_state": snapshot.get("feature_state")
            if snapshot else None,
            "majority_seen_close_time_ripple": self.majority_seen,
            "emitted": self.emitted,
            "rpc_errors": self.rpc_errors,
        }
        directory = os.path.dirname(os.path.abspath(self.state_file_path))
        os.makedirs(directory, exist_ok=True)
        tmp_path = self.state_file_path + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as fh:
            json.dump(state, fh, indent=2, sort_keys=True)
            fh.write("\n")
        os.replace(tmp_path, self.state_file_path)

    # -- logging --------------------------------------------------------

    def _write_line(self, line):
        self._log_fh.write(json.dumps(line, sort_keys=True) + "\n")
        self._log_fh.flush()

    def _emit_alert(self, level, snapshot, extra):
        self.last_alert_id += 1
        self.level = level
        now_unix = int(self.clock())
        alert = {
            "type": "alert",
            "alert_id": self.last_alert_id,
            "timestamp_iso": iso_unix(now_unix),
            "timestamp_unix": now_unix,
            "level": level,
            "subject": self.subject,
            "validated_ledger": dict(self.last_validated),
            "feature_state": snapshot.get("feature_state"),
            "amendments_object": snapshot.get("amendments_object"),
            "server_info_warnings": snapshot.get("server_info_warnings"),
            "evidence": snapshot.get("evidence", {}),
        }
        alert.update(extra)
        self._write_line(alert)
        return alert

    # -- RPC ------------------------------------------------------------

    def rpc(self, method, params=None):
        return rpc_call(self.rpc_port, method, params)

    def poll_once(self):
        """One poll: feature + server_info + ledger_entry(Amendments).
        Returns the snapshot dict (or None when every call failed)."""
        now_unix = int(self.clock())
        feature_reply = self.rpc("feature")
        server_reply = self.rpc("server_info")
        entry_reply = self.rpc("ledger_entry",
                               {"index": AMENDMENTS_INDEX,
                                "ledger_index": "validated"})
        errors = {}
        for name, reply in (("feature", feature_reply),
                            ("server_info", server_reply),
                            ("ledger_entry", entry_reply)):
            if not isinstance(reply, dict) or "error" in reply \
                    or "result" not in reply:
                errors[name] = reply.get("error", "missing result") \
                    if isinstance(reply, dict) else "non-dict reply"
        if len(errors) == 3:
            self.rpc_errors += 1
            self._write_line({"type": "error",
                              "timestamp_iso": iso_unix(now_unix),
                              "timestamp_unix": now_unix,
                              "error": "all RPC calls failed",
                              "detail": errors})
            self._write_state(self.last_snapshot or {})
            return None
        if errors:
            self.rpc_errors += 1
            self._write_line({"type": "error",
                              "timestamp_iso": iso_unix(now_unix),
                              "timestamp_unix": now_unix,
                              "error": "partial RPC failure",
                              "detail": errors})

        # Feature state for the subject (verbatim subset: the whole
        # entry as returned, keyed by amendment id).
        subject_id = None
        feature_state = None
        features = feature_reply.get("result", {}).get("features", {}) \
            if "result" in feature_reply else {}
        if isinstance(features, dict):
            for key, val in features.items():
                if isinstance(val, dict) and val.get("name") == self.subject:
                    subject_id = key
                    feature_state = dict(val)
                    break

        # Validated ledger + warnings from server_info.
        info = server_reply.get("result", {}).get("info", {}) \
            if "result" in server_reply else {}
        validated = info.get("validated_ledger", {}) \
            if isinstance(info, dict) else {}
        if validated.get("seq") is not None:
            self.last_validated = {"seq": validated.get("seq"),
                                   "hash": validated.get("hash")}
        warnings = info.get("warnings") if isinstance(info, dict) else None
        amendment_blocked = info.get("amendment_blocked") \
            if isinstance(info, dict) else None

        # Amendments object (verbatim subset: index / ledger / the
        # subject's Majority entry / whether the subject is listed
        # as enabled). The full node carries every enabled amendment
        # id and is not copied verbatim; the subject's entries are.
        node = entry_reply.get("result", {}).get("node", {}) \
            if "result" in entry_reply else {}
        majority_entry = majority_entry_for(node, subject_id)
        enabled_ids = node.get("Amendments", []) \
            if isinstance(node, dict) else []
        subject_enabled_in_ledger = bool(
            subject_id and isinstance(enabled_ids, list)
            and any(isinstance(a, str) and a.upper() == subject_id.upper()
                    for a in enabled_ids))
        amendments_object = {
            "index": entry_reply.get("result", {}).get("index"),
            "ledger_index": entry_reply.get("result", {}).get("ledger_index"),
            "ledger_hash": entry_reply.get("result", {}).get("ledger_hash"),
            "majority_entry": majority_entry,
            "subject_enabled_in_ledger": subject_enabled_in_ledger,
        }

        # Majority CloseTime: prefer the feature state's "majority"
        # field; fall back to the Amendments object entry.
        majority_close = None
        if isinstance(feature_state, dict) \
                and isinstance(feature_state.get("majority"), int):
            majority_close = feature_state["majority"]
        elif majority_entry is not None:
            close = majority_entry.get("Majority", {}).get("CloseTime")
            if isinstance(close, int):
                majority_close = close

        vetoed = feature_state.get("vetoed") \
            if isinstance(feature_state, dict) else None
        enabled = feature_state.get("enabled") \
            if isinstance(feature_state, dict) else None
        # After activation the feature entry drops "vetoed" and
        # "majority" entirely; enabled true is the signal then.
        snapshot = {
            "timestamp_unix": now_unix,
            "timestamp_iso": iso_unix(now_unix),
            "subject_id": subject_id,
            "feature_state": feature_state,
            "vetoed": vetoed,
            "enabled": enabled,
            "majority_present": majority_close is not None,
            "majority_close_time_ripple": majority_close,
            "amendments_object": amendments_object,
            "server_info_warnings": warnings,
            "amendment_blocked": amendment_blocked,
            "validated_ledger": dict(self.last_validated),
            "rpc_errors": dict(errors),
        }
        snapshot["evidence"] = self._evidence(snapshot)
        self._evaluate(snapshot)
        return snapshot

    def _evidence(self, snapshot):
        """Exact supporting evidence: field names + values."""
        ev = {
            "feature_rpc": {
                "subject": self.subject,
                "subject_id": snapshot.get("subject_id"),
                "supported": (snapshot.get("feature_state") or {}).get("supported"),
                "enabled": snapshot.get("enabled"),
                "vetoed": snapshot.get("vetoed"),
                "majority_close_time_ripple":
                    snapshot.get("majority_close_time_ripple"),
                "vote_count": (snapshot.get("feature_state") or {}).get("count"),
                "threshold": (snapshot.get("feature_state") or {}).get("threshold"),
                "validations": (snapshot.get("feature_state") or {}).get("validations"),
            },
            "amendments_object": {
                "index": AMENDMENTS_INDEX,
                "majority_entry": snapshot["amendments_object"]["majority_entry"],
                "subject_enabled_in_ledger":
                    snapshot["amendments_object"]["subject_enabled_in_ledger"],
            },
            "server_info": {
                "validated_ledger_seq":
                    snapshot["validated_ledger"].get("seq"),
                "validated_ledger_hash":
                    snapshot["validated_ledger"].get("hash"),
                "warnings": snapshot.get("server_info_warnings"),
                "amendment_blocked": snapshot.get("amendment_blocked"),
            },
        }
        close = snapshot.get("majority_close_time_ripple")
        if close is not None:
            expected_unix = ripple_to_unix(close) + self.hold_seconds
            ev["timing"] = self._timing(close, expected_unix,
                                        int(self.clock()))
        return ev

    def _timing(self, majority_close_ripple, expected_unix, now_unix):
        remaining = expected_unix - now_unix
        return {
            "majority_close_time_ripple": majority_close_ripple,
            "majority_close_time_unix": ripple_to_unix(majority_close_ripple),
            "majority_close_time_iso":
                iso_unix(ripple_to_unix(majority_close_ripple)),
            "hold_seconds": self.hold_seconds,
            "expected_activation_unix": expected_unix,
            "expected_activation_iso": iso_unix(expected_unix),
            "now_unix": now_unix,
            "now_iso": iso_unix(now_unix),
            "seconds_remaining": remaining,
            "arithmetic": "%d - %d = %d" % (expected_unix, now_unix, remaining),
            "verdict": "IN_WINDOW" if remaining > 0 else "TOO_LATE",
        }

    def _veto_command(self):
        """The exact veto command JSON (admin RPC). The agent emits
        this; it NEVER sends it."""
        command = {"method": "feature",
                   "params": [{"feature": self.subject, "vetoed": True}]}
        return {"command": command,
                "command_json": json.dumps(command, separators=(",", ":"))}

    # -- state machine ----------------------------------------------------

    def _evaluate(self, snapshot):
        prev = self.last_snapshot
        first_poll = prev is None

        # Per-poll summary line (compact, every poll).
        self._write_line({
            "type": "poll",
            "timestamp_iso": snapshot["timestamp_iso"],
            "timestamp_unix": snapshot["timestamp_unix"],
            "validated_ledger": snapshot["validated_ledger"],
            "subject": {
                "name": self.subject,
                "vetoed": snapshot.get("vetoed"),
                "enabled": snapshot.get("enabled"),
                "majority_present": snapshot.get("majority_present"),
                "majority_close_time_ripple":
                    snapshot.get("majority_close_time_ripple"),
            },
            "level": self.level,
        })

        if first_poll:
            self._write_line({
                "type": "info",
                "timestamp_iso": snapshot["timestamp_iso"],
                "timestamp_unix": snapshot["timestamp_unix"],
                "message": "baseline observed; state-file resume: %s"
                           % ("yes" if self.last_alert_id else "no"),
                "level": self.level,
                "last_alert_id": self.last_alert_id,
            })
            self._emit_alert("INFO", snapshot, {
                "message": "baseline: first successful poll",
                "state": "IDLE" if snapshot.get("vetoed") else "OBSERVED",
            })

        # State-change line (full previous/current snapshot) whenever
        # the tracked tuple changes.
        tracked = (snapshot.get("vetoed"), snapshot.get("enabled"),
                   snapshot.get("majority_present"),
                   snapshot.get("majority_close_time_ripple"))
        prev_tracked = None
        if isinstance(prev, dict):
            prev_tracked = (prev.get("vetoed"), prev.get("enabled"),
                            prev.get("majority_present"),
                            prev.get("majority_close_time_ripple"))
        if first_poll or tracked != prev_tracked:
            self._write_line({
                "type": "state_change",
                "timestamp_iso": snapshot["timestamp_iso"],
                "timestamp_unix": snapshot["timestamp_unix"],
                "previous": prev_tracked,
                "current": tracked,
                "validated_ledger": snapshot["validated_ledger"],
            })

        vetoed = snapshot.get("vetoed")
        enabled = snapshot.get("enabled")
        majority_present = snapshot.get("majority_present")
        close = snapshot.get("majority_close_time_ripple")

        # WATCH: vote flipped up (vetoed false), no majority, not enabled.
        if vetoed is False and not enabled and not majority_present \
                and not self.emitted["watch"]:
            self.emitted["watch"] = True
            self._emit_alert("WATCH", snapshot, {
                "message": "vote-up observed: subject vetoed=false, "
                           "no majority recorded yet",
                "transition": "IDLE -> VOTE_UP",
            })

        # Majority bookkeeping: remember every majority CloseTime seen.
        if majority_present and close is not None:
            self.majority_seen = close

        # WARN: majority recorded (first sight of this CloseTime).
        if majority_present and close is not None \
                and self.emitted["warn_close_time"] != close:
            self.emitted["warn_close_time"] = close
            self._emit_alert("WARN", snapshot, {
                "message": "majority recorded for subject",
                "transition": "VOTE_UP -> MAJORITY_RECORDED",
                "timing": snapshot["evidence"]["timing"],
            })

        # ACT: majority recorded and inside (or past) the act threshold.
        if majority_present and close is not None and not enabled \
                and self.emitted["act_close_time"] != close:
            timing = snapshot["evidence"]["timing"]
            if timing["seconds_remaining"] <= self.act_threshold_seconds:
                self.emitted["act_close_time"] = close
                self._emit_alert("ACT", snapshot, {
                    "message": "veto window closing: seconds_remaining "
                               "<= act threshold; veto command below",
                    "transition": "MAJORITY_RECORDED -> ACT",
                    "veto_command": self._veto_command()["command"],
                    "veto_command_json":
                        self._veto_command()["command_json"],
                    "evidence_bundle": {
                        "majority_close_time_ripple": close,
                        "majority_close_time_unix": ripple_to_unix(close),
                        "validated_ledger_seq":
                            snapshot["validated_ledger"].get("seq"),
                        "validated_ledger_hash":
                            snapshot["validated_ledger"].get("hash"),
                        "feature_state": snapshot.get("feature_state"),
                        "amendments_object_entry":
                            snapshot["amendments_object"]["majority_entry"],
                    },
                    "timing": timing,
                })

        # CLEARED: a recorded majority disappeared after a veto
        # (majority field absent, enabled false).
        if self.majority_seen is not None and not majority_present \
                and enabled is False and not self.emitted["cleared"]:
            self.emitted["cleared"] = True
            self._emit_alert("CLEARED", snapshot, {
                "message": "recorded majority cleared after veto; "
                           "subject not enabled",
                "transition": "MAJORITY_RECORDED -> MAJORITY_CLEARED",
                "cleared_majority_close_time_ripple": self.majority_seen,
            })

        # TOO_LATE: enabled while a majority was recorded (veto window
        # expired). The feature entry drops "majority" once enabled,
        # so majority_seen (or the ledger Amendments list) is the
        # evidence, not a live majority field.
        if enabled is True and not self.emitted["too_late"] and (
                self.majority_seen is not None
                or snapshot["amendments_object"]["subject_enabled_in_ledger"]):
            self.emitted["too_late"] = True
            self._emit_alert("TOO_LATE", snapshot, {
                "message": "subject enabled while a majority was "
                           "recorded; veto window expired",
                "transition": "MAJORITY_RECORDED -> ENABLED",
                "majority_close_time_ripple": self.majority_seen,
                "majority_observed_by_agent":
                    self.majority_seen is not None,
            })

        # A fresh vetoed=true baseline resets the vote-up episode so a
        # later un-veto alerts again; a cleared majority resets the
        # majority episode flags for a later majority.
        if vetoed is True and not majority_present and enabled is False:
            self.emitted["watch"] = False
            if self.emitted["cleared"]:
                self.emitted["warn_close_time"] = None
                self.emitted["act_close_time"] = None
                self.emitted["cleared"] = False
                self.majority_seen = None

        self.last_snapshot = snapshot
        self._write_state(snapshot)

    # -- run loop ---------------------------------------------------------

    def run(self, run_seconds=None):
        start = time.monotonic()
        try:
            while not self.stop_requested:
                if run_seconds is not None \
                        and time.monotonic() - start >= run_seconds:
                    break
                self.poll_once()
                if run_seconds is not None \
                        and time.monotonic() - start >= run_seconds:
                    break
                deadline = time.monotonic() + self.poll_seconds
                while time.monotonic() < deadline:
                    if self.stop_requested:
                        break
                    time.sleep(min(0.5, deadline - time.monotonic()))
        finally:
            try:
                self._log_fh.close()
            except Exception:
                pass
        return 0

    def request_stop(self, *_args):
        self.stop_requested = True


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Amendment-watch agent: poll a postfiatd lab node "
                    "and emit watch/warn/act alerts with evidence. "
                    "Stdlib only. The agent never issues a veto; it "
                    "only emits the veto command for the operator.")
    ap.add_argument("--rpc-port", type=int, default=5005)
    ap.add_argument("--subject", default="PF_ValidatorVoteTracking")
    ap.add_argument("--hold-seconds", type=int, default=900)
    ap.add_argument("--poll-seconds", type=float, default=5)
    ap.add_argument("--act-threshold-seconds", type=int, default=300)
    ap.add_argument("--alert-log", required=True)
    ap.add_argument("--state-file", required=True)
    ap.add_argument("--run-seconds", type=float, default=None,
                    help="stop cleanly (exit 0) after N seconds; "
                         "omit to run until SIGTERM/SIGINT")
    args = ap.parse_args(argv)
    agent = AmendmentWatchAgent(
        rpc_port=args.rpc_port, subject=args.subject,
        hold_seconds=args.hold_seconds, poll_seconds=args.poll_seconds,
        act_threshold_seconds=args.act_threshold_seconds,
        alert_log_path=args.alert_log, state_file_path=args.state_file)
    signal.signal(signal.SIGTERM, agent.request_stop)
    signal.signal(signal.SIGINT, agent.request_stop)
    print("amendment-watch agent: subject=%s rpc_port=%d hold=%ds "
          "poll=%.1fs act_threshold=%ds alert_log=%s state_file=%s"
          % (args.subject, args.rpc_port, args.hold_seconds,
             args.poll_seconds, args.act_threshold_seconds,
             args.alert_log, args.state_file), flush=True)
    return agent.run(run_seconds=args.run_seconds)


if __name__ == "__main__":
    sys.exit(main())
