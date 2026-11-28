#!/usr/bin/env python3
"""Drill runner: amendment-watch agent scenarios on a live lab node.

Drives the reference build (postfiatd, pinned commit
0085a1ff885d6a446369cf73a4430f75af22be55) through its JSON-RPC interface
and runs the stdlib-only agent (scripts/harness/agent.py) against it
as a subprocess. Reuses the lab harness (scripts/harness/lab.py):
TopologyA, rpc, write_cfg, close_past_flag, ledger_entry_amendments,
feature, Recorder — imported, not forked.

Scenarios (each run twice; the agent only EMITS the veto command,
this runner executes it):
  vote-up-run1/2       genesis vetoed -> un-veto -> agent WATCH
  majority-run1/2      vote-up -> close past flag -> agent WARN
  veto-in-time-run1/2  vote-up -> majority -> WARN -> ACT -> veto
                       executed -> close past flag -> agent CLEARED
  veto-too-late-run1/2 vote-up -> majority -> WARN -> sleep out the
                       full hold -> close past flag -> enabled true
                       -> agent TOO_LATE -> veto executed anyway ->
                       still enabled true
  gen-seeds            validator keys for the lab node (reuses the
                       prior pack's recorded seeds when present,
                       else generates fresh ones)

Every drill writes record.json + unedited rpc.log + the agent's
alerts.jsonl into pack/drills/<scenario>-run<N>/. Lab runtime
directories live OUTSIDE the pack, under <task-dir>/lab/ (never
inside pack/), so they are not shipped. Records contain full
SHA-256 values, ledger sequences and hashes, and verbatim alerts.
Nothing is edited after the fact.

Usage:
  python3 scripts/harness/agent_drills.py gen-seeds \
      --binary <path-to-postfiatd> --work <lab-dir> \
      --record drills/gen-seeds
  python3 scripts/harness/agent_drills.py vote-up-run1 \
      --binary <path-to-postfiatd> --work <lab-dir> \
      --record drills/vote-up-run1
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lab

HERE = os.path.dirname(os.path.abspath(__file__))
PACK = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
TASK_DIR = os.path.dirname(PACK)
AGENT_PY = os.path.join(HERE, "agent.py")
PIN = lab.PIN
SUBJECT = lab.SUBJECT
BINARY_SHA256 = "912ed6e460f67b0a1793a58d85acc996f97dfe64389ee0dcc6302083c5edf727"
HOLD_SECONDS = lab.HOLD_SECONDS
ACT_THRESHOLD_SECONDS = 300
POLL_SECONDS = 5
DEFAULT_BINARY = os.path.expanduser(
    "~/workspace/postfiatd-pin-0085a1f/build/postfiatd")
DEFAULT_WORK = os.path.join(TASK_DIR, "lab")
PRIOR_SEEDS_RECORD = os.path.expanduser(
    "~/workspace/goals/postfiat-task-node-connection/hidden_files/"
    "task-617d6951/pack/drills/gen-seeds/record.json")

SCENARIOS = ("vote-up", "majority", "veto-in-time", "veto-too-late")
COMMANDS = ["gen-seeds"] + ["%s-run%d" % (s, n) for s in SCENARIOS
                            for n in (1, 2)]
RUN_SECONDS = {"vote-up": 600, "majority": 900,
               "veto-in-time": 1500, "veto-too-late": 2400}


def load_prior_seeds():
    """Validator keys recorded by the prior pack's gen-seeds run."""
    try:
        with open(PRIOR_SEEDS_RECORD, encoding="utf-8") as fh:
            record = json.load(fh)
    except (OSError, ValueError):
        return None
    for step in record.get("steps", []):
        seeds = step.get("data", {}).get("seeds")
        if seeds and all(s.get("validation_seed")
                         and s.get("validation_public_key")
                         for s in seeds):
            return seeds
    return None


def cmd_gen_seeds(args):
    os.makedirs(args.work, exist_ok=True)
    shutil.rmtree(args.record, ignore_errors=True)
    rec = lab.Recorder(args.record)
    rec.record["command"] = "gen-seeds"
    rec.record["binary"] = args.binary
    rec.record["binary_sha256"] = lab.sha256_file(args.binary)
    seeds_path = os.path.join(args.work, "seeds.json")
    prior = load_prior_seeds()
    if prior is not None:
        with open(seeds_path, "w", encoding="utf-8") as fh:
            json.dump({"pin": PIN, "seeds": prior}, fh, indent=2)
        rec.step("seeds_reused", {
            "count": len(prior),
            "source": "prior pack gen-seeds record (verbatim reuse; "
                      "no new keys generated)",
            "source_record": PRIOR_SEEDS_RECORD,
            "seeds_path": seeds_path,
            "seeds": prior})
        print("seeds reused from prior pack record; written to %s"
              % seeds_path)
    else:
        namespace = argparse.Namespace(
            binary=args.binary, work=args.work, record=args.record,
            count=args.count, out=seeds_path)
        lab.cmd_gen_seeds(namespace)
        print("seeds generated fresh; written to %s" % seeds_path)
    rec.save()
    return 0


class DrillCtx:
    """Holds the node + agent subprocess for one drill run."""

    def __init__(self, args, rec, run_name):
        self.args = args
        self.rec = rec
        self.run_name = run_name
        self.work = args.work
        self.record_dir = args.record
        self.node = None
        self.agent_proc = None
        self.agent_stdout = None
        self.alert_log = os.path.join(args.record, "alerts.jsonl")

    # -- node -----------------------------------------------------------

    def fresh_node(self):
        seeds = json.load(
            open(os.path.join(self.work, "seeds.json")))["seeds"]
        node = lab.TopologyA(
            self.args.binary, self.work, self.run_name,
            seeds[0]["validation_seed"], self.rec,
            pubkey=seeds[0]["validation_public_key"], network_id=0)
        seq, genesis_hash = node.start(fresh=True)
        self.rec.step("genesis", {"validated_seq": seq,
                                  "validated_hash": genesis_hash})
        subject_id = lab.check_subject_initial(node.rpc_port, self.rec)
        self.node = node
        return node, subject_id, seq, genesis_hash

    # -- agent ------------------------------------------------------------

    def start_agent(self, run_seconds):
        state_file = os.path.join(
            self.work, self.run_name + "-agent-state.json")
        if os.path.exists(state_file):
            os.remove(state_file)
        stdout_path = os.path.join(self.record_dir, "agent-stdout.log")
        self.agent_stdout = open(stdout_path, "ab")
        cmd = [sys.executable, AGENT_PY,
               "--rpc-port", "5005",
               "--subject", SUBJECT,
               "--hold-seconds", str(HOLD_SECONDS),
               "--poll-seconds", str(POLL_SECONDS),
               "--alert-log", self.alert_log,
               "--state-file", state_file,
               "--act-threshold-seconds", str(ACT_THRESHOLD_SECONDS),
               "--run-seconds", str(run_seconds)]
        proc = subprocess.Popen(cmd, stdout=self.agent_stdout,
                                stderr=subprocess.STDOUT)
        self.agent_proc = proc
        self.rec.step("agent_started", {
            "command": cmd, "pid": proc.pid,
            "alert_log": self.alert_log, "state_file": state_file,
            "note": "the agent only emits the veto command; "
                    "this runner executes it"})

    def stop_agent(self):
        if self.agent_proc is None:
            return None
        proc = self.agent_proc
        self.agent_proc = None
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=10)
        if self.agent_stdout is not None:
            self.agent_stdout.close()
            self.agent_stdout = None
        self.rec.step("agent_stopped", {"exit_code": proc.returncode})
        return proc.returncode

    def read_alerts(self):
        alerts = []
        if not os.path.exists(self.alert_log):
            return alerts
        with open(self.alert_log, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if entry.get("type") == "alert":
                    alerts.append(entry)
        return alerts

    def wait_for_alert(self, level, timeout, predicate=None):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.agent_proc is not None \
                    and self.agent_proc.poll() is not None:
                raise RuntimeError(
                    "agent exited early with code %s while waiting for "
                    "%s" % (self.agent_proc.returncode, level))
            for alert in self.read_alerts():
                if alert.get("level") == level and (
                        predicate is None or predicate(alert)):
                    return alert
            time.sleep(1)
        raise RuntimeError("timeout waiting for %s alert (%ds)"
                           % (level, timeout))

    # -- shared steps -------------------------------------------------------

    def vote_up(self):
        port = self.node.rpc_port
        lab.feature(port, self.rec, SUBJECT, vetoed=False)
        _, val = lab.feature_subject_state(port, self.rec)
        self.rec.step("vote_up", {"subject": SUBJECT,
                                  "feature_state": val})
        assert val.get("vetoed") is False, "un-veto did not flip vote up"
        watch = self.wait_for_alert("WATCH", 120)
        self.rec.step("watch_alert", {"alert": watch})
        return watch

    def majority(self):
        """vote-up, close past the first flag ledger, wait for WARN."""
        watch = self.vote_up()
        port = self.node.rpc_port
        flag_seq, closes, post_seq = lab.close_past_flag(port, self.rec)
        self.rec.step("first_flag_ledger", {
            "flag_seq": flag_seq, "ledger_accept_closes": closes,
            "post_flag_seq": post_seq})
        amend = lab.ledger_entry_amendments(port, self.rec)
        self.rec.step("amendments_object_after_first_flag",
                      {"object": amend.get("result", {})})
        _, val = lab.feature_subject_state(port, self.rec)
        majority = val.get("majority")
        self.rec.step("majority_recorded",
                      {"majority_close_time": majority,
                       "feature_state": val})
        assert majority, "no majority recorded after first flag"
        warn = self.wait_for_alert("WARN", 180)
        self.rec.step("warn_alert", {"alert": warn})
        remaining = warn["timing"]["seconds_remaining"]
        # The agent measures remaining against the wall clock, but the
        # majority CloseTime is a LEDGER-clock value. In standalone mode
        # each ledger_accept stamps a close time of at least the previous
        # close time + 1 s, so during the rapid close loop to the first
        # flag ledger the ledger clock gains on the wall clock (about
        # 0.4 s per close on this machine; +97 s over 254 closes in
        # majority-run1). The excess over the hold is that skew, bounded
        # by one second per ledger closed in the flag interval (256).
        skew = remaining - HOLD_SECONDS
        self.rec.step("warn_timing_skew", {
            "seconds_remaining": remaining,
            "hold_seconds": HOLD_SECONDS,
            "ledger_clock_skew_seconds": skew,
            "note": "majority CloseTime is ledger-clock time; wall-clock "
                    "remaining exceeds the hold by the skew accumulated "
                    "while closing rapidly to the flag ledger"})
        assert 0 < remaining <= HOLD_SECONDS + lab.FLAG_INTERVAL, \
            "WARN seconds_remaining not sane: %s" % remaining
        return {"watch": watch, "warn": warn,
                "majority_close_time": majority,
                "flag_seq": flag_seq, "post_flag_seq": post_seq}

    def execute_veto(self, act_alert=None):
        """Execute the veto command the agent emitted (admin RPC).
        The agent never sends this itself; the operator does."""
        port = self.node.rpc_port
        if act_alert is not None and act_alert.get("veto_command"):
            params = act_alert["veto_command"]["params"][0]
        else:
            params = {"feature": SUBJECT, "vetoed": True}
        reply = lab.rpc(port, "feature", params, self.rec)
        seq, _, _ = lab.validated_ledger(port, self.rec)
        self.rec.step("veto_executed", {
            "params": params, "reply": reply.get("result", {}),
            "veto_ledger_seq": seq,
            "source": "veto command from ACT alert"
                      if act_alert is not None else "constructed"})
        return seq

    def final_feature_state(self):
        _, val = lab.feature_subject_state(self.node.rpc_port, self.rec)
        self.rec.step("final_feature_state", {"feature_state": val})
        return val


# ---------------------------------------------------------------- scenarios

def scenario_vote_up(ctx, rec, run):
    node, _, seq, genesis_hash = ctx.fresh_node()
    ctx.start_agent(RUN_SECONDS["vote-up"])
    time.sleep(POLL_SECONDS + 2)  # let the baseline poll land first
    watch = ctx.vote_up()
    final = ctx.final_feature_state()
    ctx.stop_agent()
    node.stop()
    return {"outcome": "PASS",
            "assertions": ["WATCH alert observed (alert_id %d)"
                           % watch["alert_id"],
                           "final vetoed=false, enabled=false"],
            "genesis_seq": seq, "genesis_hash": genesis_hash,
            "watch_alert_id": watch["alert_id"],
            "majority_close_time": None, "veto_ledger_seq": None,
            "final_feature_state": final}


def scenario_majority(ctx, rec, run):
    node, _, seq, genesis_hash = ctx.fresh_node()
    ctx.start_agent(RUN_SECONDS["majority"])
    time.sleep(POLL_SECONDS + 2)
    info = ctx.majority()
    warn = info["warn"]
    final = ctx.final_feature_state()
    ctx.stop_agent()
    node.stop()
    return {"outcome": "PASS",
            "assertions": [
                "WATCH alert observed (alert_id %d)"
                % info["watch"]["alert_id"],
                "WARN alert observed (alert_id %d)"
                % warn["alert_id"],
                "WARN seconds_remaining %d (0 < r <= hold %d + one flag "
                "interval %d for ledger-clock skew)"
                % (warn["timing"]["seconds_remaining"], HOLD_SECONDS,
                   lab.FLAG_INTERVAL),
                "expected_activation_unix %d"
                % warn["timing"]["expected_activation_unix"]],
            "genesis_seq": seq, "genesis_hash": genesis_hash,
            "flag_seq": info["flag_seq"],
            "post_flag_seq": info["post_flag_seq"],
            "majority_close_time": info["majority_close_time"],
            "warn_alert_id": warn["alert_id"],
            "watch_alert_id": info["watch"]["alert_id"],
            "veto_ledger_seq": None,
            "final_feature_state": final}


def scenario_veto_in_time(ctx, rec, run):
    node, _, seq, genesis_hash = ctx.fresh_node()
    ctx.start_agent(RUN_SECONDS["veto-in-time"])
    time.sleep(POLL_SECONDS + 2)
    info = ctx.majority()
    act = ctx.wait_for_alert("ACT", 900)
    rec.step("act_alert", {"alert": act})
    assert act["timing"]["verdict"] == "IN_WINDOW", \
        "ACT verdict not IN_WINDOW: %s" % act["timing"]["verdict"]
    veto_seq = ctx.execute_veto(act_alert=act)
    flag_seq2, closes2, post_seq2 = lab.close_past_flag(
        node.rpc_port, rec)
    rec.step("second_flag_ledger", {
        "flag_seq": flag_seq2, "closes": closes2,
        "post_flag_seq": post_seq2})
    cleared = ctx.wait_for_alert("CLEARED", 180)
    rec.step("cleared_alert", {"alert": cleared})
    final = ctx.final_feature_state()
    assert final.get("enabled") is False, \
        "subject enabled after in-time veto"
    assert "majority" not in final, \
        "majority not cleared after in-time veto"
    amend = lab.ledger_entry_amendments(node.rpc_port, rec)
    rec.step("amendments_object_final",
             {"object": amend.get("result", {})})
    ctx.stop_agent()
    node.stop()
    return {"outcome": "PASS",
            "assertions": [
                "WARN alert observed (alert_id %d)"
                % info["warn"]["alert_id"],
                "ACT alert observed (alert_id %d), verdict IN_WINDOW, "
                "seconds_remaining %d at ACT"
                % (act["alert_id"], act["timing"]["seconds_remaining"]),
                "veto executed at ledger %d" % veto_seq,
                "CLEARED alert observed (alert_id %d)"
                % cleared["alert_id"],
                "final enabled=false, majority absent"],
            "genesis_seq": seq, "genesis_hash": genesis_hash,
            "flag_seq": info["flag_seq"],
            "post_flag_seq": info["post_flag_seq"],
            "majority_close_time": info["majority_close_time"],
            "warn_alert_id": info["warn"]["alert_id"],
            "act_alert_id": act["alert_id"],
            "cleared_alert_id": cleared["alert_id"],
            "veto_ledger_seq": veto_seq,
            "final_feature_state": final}


def scenario_veto_too_late(ctx, rec, run):
    node, _, seq, genesis_hash = ctx.fresh_node()
    ctx.start_agent(RUN_SECONDS["veto-too-late"])
    time.sleep(POLL_SECONDS + 2)
    info = ctx.majority()
    rec.log("waiting out the 15-minute hold (%d s) ..." % HOLD_SECONDS)
    time.sleep(HOLD_SECONDS + 30)
    flag_seq2, closes2, post_seq2 = lab.close_past_flag(
        node.rpc_port, rec)
    rec.step("second_flag_ledger", {
        "flag_seq": flag_seq2, "closes": closes2,
        "post_flag_seq": post_seq2})
    _, val = lab.feature_subject_state(node.rpc_port, rec)
    rec.step("after_hold_expiry", {"feature_state": val})
    assert val.get("enabled") is True, "subject did not enable"
    # TOO_LATE, or an ACT alert whose verdict is TOO_LATE.
    late_alert = None
    late_kind = None
    try:
        late_alert = ctx.wait_for_alert("TOO_LATE", 120)
        late_kind = "TOO_LATE"
        rec.step("too_late_alert", {"alert": late_alert})
    except RuntimeError:
        acts = [a for a in ctx.read_alerts()
                if a.get("level") == "ACT"
                and a.get("timing", {}).get("verdict") == "TOO_LATE"]
        assert acts, "no TOO_LATE alert and no ACT with TOO_LATE verdict"
        late_alert = acts[-1]
        late_kind = "ACT(TOO_LATE)"
        rec.step("act_too_late_alert", {"alert": late_alert})
    veto_seq = ctx.execute_veto(
        act_alert=late_alert if late_kind == "ACT(TOO_LATE)" else None)
    lab.close_n(node.rpc_port, rec, 3)
    final = ctx.final_feature_state()
    assert final.get("enabled") is True, \
        "late veto disabled the subject (it must stay enabled)"
    ctx.stop_agent()
    node.stop()
    return {"outcome": "PASS",
            "assertions": [
                "WARN alert observed (alert_id %d)"
                % info["warn"]["alert_id"],
                "%s alert observed (alert_id %d)"
                % (late_kind, late_alert["alert_id"]),
                "subject enabled=true after hold expiry",
                "veto executed at ledger %d anyway" % veto_seq,
                "final enabled=true after late veto + 3 closes"],
            "genesis_seq": seq, "genesis_hash": genesis_hash,
            "flag_seq": info["flag_seq"],
            "post_flag_seq": info["post_flag_seq"],
            "majority_close_time": info["majority_close_time"],
            "warn_alert_id": info["warn"]["alert_id"],
            "too_late_alert_id": late_alert["alert_id"],
            "too_late_kind": late_kind,
            "veto_ledger_seq": veto_seq,
            "final_feature_state": final}


SCENARIO_FUNCS = {"vote-up": scenario_vote_up,
                  "majority": scenario_majority,
                  "veto-in-time": scenario_veto_in_time,
                  "veto-too-late": scenario_veto_too_late}


def run_drill(args, scenario, run):
    run_name = "%s-run%d" % (scenario, run)
    shutil.rmtree(args.record, ignore_errors=True)
    rec = lab.Recorder(args.record)
    rec.record["command"] = run_name
    rec.record["scenario"] = scenario
    rec.record["run"] = run
    rec.record["binary"] = args.binary
    rec.record["binary_sha256"] = lab.sha256_file(args.binary)
    ctx = DrillCtx(args, rec, run_name)
    try:
        outcome = SCENARIO_FUNCS[scenario](ctx, rec, run)
    except Exception as exc:
        try:
            ctx.stop_agent()
        except Exception:
            pass
        try:
            if ctx.node is not None and ctx.node.proc is not None \
                    and ctx.node.proc.poll() is None:
                ctx.node.stop()
        except Exception:
            pass
        rec.record["outcome"] = {"outcome": "FAIL",
                                 "error": "%s: %s" % (type(exc).__name__,
                                                      exc)}
        rec.save()
        print("drill %s FAILED: %s" % (run_name, exc), flush=True)
        return 1
    alerts = ctx.read_alerts()
    rec.record["agent_alerts"] = [
        {"alert_id": a["alert_id"], "level": a["level"]} for a in alerts]
    rec.record["alerts_jsonl_sha256"] = lab.sha256_file(ctx.alert_log)
    rec.record["outcome"] = outcome
    rec.save()
    print("drill %s PASS" % run_name, flush=True)
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("command", choices=COMMANDS)
    ap.add_argument("--binary", default=DEFAULT_BINARY)
    ap.add_argument("--work", default=DEFAULT_WORK,
                    help="lab runtime dir (OUTSIDE the pack; default: "
                         "<task-dir>/lab)")
    ap.add_argument("--record", required=True,
                    help="record dir, e.g. drills/vote-up-run1")
    ap.add_argument("--count", type=int, default=3)
    args = ap.parse_args()

    if args.command == "gen-seeds":
        return cmd_gen_seeds(args)
    scenario, run = args.command.rsplit("-run", 1)
    return run_drill(args, scenario, int(run))


if __name__ == "__main__":
    sys.exit(main())
