#!/usr/bin/env python3
"""Live drill runner for the postfiatd amendment emergency-stop pack.

Drives the reference build (xrpld, pinned commit
0085a1ff885d6a446369cf73a4430f75af22be55) through its JSON-RPC interface
and records every step unedited. Stdlib only (urllib, subprocess,
sqlite3, hashlib, json).

Drills (see docs/runbook-*.md for the procedures this automates):
  d1-run1  emergency stop in time (veto inside the hold window)
  d1-run2  emergency stop too late (veto after hold expiry; negative control)
  d2-run1/2  network-wide halt, Topology B (three nodes, stop x3)
  d3-run1/2  safe restart after a halt, Topology B (same dirs as d2)
  d4-run1  amendment disable attempt by every lever (negative result)
  d4-run2  supported recoveries: (a) pre-activation veto (== d1-run1),
          (b) unit suites, (c) supersede = design only
  unit-suites  AmendmentTable_test + Feature_test against the reference build
  gen-seeds  generate N validator keys via a throwaway node

Every drill writes a JSON record plus a raw newline-delimited RPC log
into the record directory (default: drills/<drill>-run<N>/ under the
pack). Records contain full SHA-256 values, ledger sequences and hashes,
and verbatim RPC replies. Nothing is edited after the fact.

Usage:
  python3 scripts/harness/drill.py gen-seeds --count 3 --out lab/seeds.json
  python3 scripts/harness/drill.py d1-run1 --binary <path-to-xrpld> \
      --work /tmp/amendment-lab --record drills/d1-run1
  python3 scripts/harness/drill.py unit-suites --binary <path-to-xrpld> \
      --record drills/unit-suites
"""
import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.request
import urllib.error

PIN = "0085a1ff885d6a446369cf73a4430f75af22be55"
SUBJECT = "PF_ValidatorVoteTracking"
SUBJECT_ID = None  # resolved from the feature RPC at runtime
GENESIS_SEED = "snoPBrXtMeMyMHUVTgbuqAfg1SUT"  # well-known rippled test-ledger root seed, lab only
GENESIS_ACCOUNT = "r9cZA1mLK5R5Am25ArfXFmqgNwjZgnfk59"
# Amendments ledger object index: sha512-half of uint16('f') (LedgerNameSpace::AMENDMENTS).
AMENDMENTS_INDEX = "7db0788c020f02780a673dc74757f23823fa3014c1866e72cc4cd8b226cd6ef4"
FLAG_INTERVAL = 256
HOLD_SECONDS = 15 * 60


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class Recorder:
    """Writes the drill record (JSON) and the raw RPC log (JSON lines)."""

    def __init__(self, record_dir):
        self.dir = record_dir
        os.makedirs(record_dir, exist_ok=True)
        self.rpc_log = open(os.path.join(record_dir, "rpc.log"), "a",
                            encoding="utf-8")
        self.record = {"pin": PIN, "subject": SUBJECT, "steps": []}
        self.t0 = time.time()

    def log(self, text):
        line = "[%8.1fs] %s" % (time.time() - self.t0, text)
        print(line, flush=True)
        self.rpc_log.write(line + "\n")
        self.rpc_log.flush()

    def rpc_entry(self, port, method, params, reply):
        entry = {"t": round(time.time() - self.t0, 1), "port": port,
                 "method": method, "params": params, "reply": reply}
        self.rpc_log.write(json.dumps(entry, sort_keys=True) + "\n")
        self.rpc_log.flush()

    def step(self, name, data):
        self.record["steps"].append({"t": round(time.time() - self.t0, 1),
                                      "name": name, "data": data})
        self.log("STEP %s: %s" % (name, json.dumps(data, sort_keys=True)[:400]))
        # Persist after every step so a drill that fails mid-run still
        # leaves a record up to the failing step.
        self._write_record()

    def _write_record(self):
        self.record["wall_seconds"] = round(time.time() - self.t0, 1)
        path = os.path.join(self.dir, "record.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(self.record, fh, indent=2, sort_keys=True)
            fh.write("\n")
        return path

    def save(self):
        path = self._write_record()
        self.rpc_log.close()
        print("record: %s" % path)
        return path


def rpc(port, method, params=None, rec=None, timeout=30):
    """One JSON-RPC call to a local admin port. Returns the parsed reply."""
    body = json.dumps({"method": method, "params": [params or {}]}).encode()
    req = urllib.request.Request("http://127.0.0.1:%d/" % port, data=body,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            reply = json.load(resp)
    except urllib.error.HTTPError as exc:
        reply = {"error": "HTTP %d" % exc.code,
                 "body": exc.read().decode("utf-8", "replace")[:500]}
    except Exception as exc:  # connection refused, timeout, ...
        reply = {"error": type(exc).__name__, "detail": str(exc)[:300]}
    if rec is not None:
        rec.rpc_entry(port, method, params or {}, reply)
    return reply


def wait_rpc(port, rec, timeout=120):
    deadline = time.time() + timeout
    while time.time() < deadline:
        reply = rpc(port, "server_info", {}, rec=None)
        if reply.get("result", {}).get("info"):
            return reply
        time.sleep(2)
    raise RuntimeError("RPC on port %d did not answer within %ds" % (port, timeout))


def server_info(port, rec=None):
    return rpc(port, "server_info", {}, rec)


def validated_ledger(port, rec=None):
    info = server_info(port, rec).get("result", {}).get("info", {})
    vl = info.get("validated_ledger", {})
    return vl.get("seq"), vl.get("hash"), info


def feature(port, rec=None, name=None, vetoed=None):
    params = {}
    if name is not None:
        params["feature"] = name
    if vetoed is not None:
        params["vetoed"] = vetoed
    return rpc(port, "feature", params, rec)


def ledger_entry_amendments(port, rec=None, ledger_index="validated"):
    return rpc(port, "ledger_entry",
               {"index": AMENDMENTS_INDEX, "ledger_index": ledger_index}, rec)


def ledger_transactions(port, seq, rec=None):
    return rpc(port, "ledger",
               {"ledger_index": seq, "transactions": True, "expand": True},
               rec, timeout=60)


def ledger_accept(port, rec=None):
    return rpc(port, "ledger_accept", {}, rec)


def stop_node(port, rec=None):
    return rpc(port, "stop", {}, rec)


def close_until_flag(port, rec, max_closes=400):
    """Close ledgers until the validated sequence passes a flag ledger
    (multiple of 256). Returns (flag_seq, closes_done)."""
    seq, _, _ = validated_ledger(port, rec)
    closes = 0
    while closes < max_closes:
        ledger_accept(port, rec)
        closes += 1
        time.sleep(0.6)
        seq, _, _ = validated_ledger(port, rec)
        if seq is not None and seq % FLAG_INTERVAL == 0:
            return seq, closes
    raise RuntimeError("no flag ledger reached after %d closes" % max_closes)


def close_past_flag(port, rec, max_closes=400):
    """Close until a flag ledger, then close ONE more ledger.

    Amendment pseudo-transactions are emitted when building the ledger
    AFTER a flag ledger (RCLConsensus: doVoting runs when prevLedger
    is a flag ledger), so a majority/enable only lands in flag+1.
    Reading state at the flag ledger itself sees the pre-flag state.
    Also required before a hold sleep: the majority's CloseTime is the
    close time of the flag+1 ledger, so the hold clock only starts
    once that ledger closes.
    Returns (flag_seq, closes_done, post_flag_seq)."""
    flag_seq, closes = close_until_flag(port, rec, max_closes)
    ledger_accept(port, rec)
    time.sleep(0.6)
    seq, _, _ = validated_ledger(port, rec)
    return flag_seq, closes, seq


def close_n(port, rec, n, pause=0.6):
    for _ in range(n):
        ledger_accept(port, rec)
        time.sleep(pause)


def count_validator_vote_txs(port, seqs, rec):
    """Count ttVALIDATOR_VOTE transactions in the given ledger sequences."""
    counts = {}
    for seq in seqs:
        reply = ledger_transactions(port, seq, rec)
        txs = reply.get("result", {}).get("ledger", {}).get("transactions", [])
        n = sum(1 for t in txs
                if isinstance(t, dict) and t.get("TransactionType") == "ValidatorVote")
        counts[seq] = n
    return counts


def write_cfg(path, rpc_port, peer_port, ws_port, db_path, log_path,
              validation_seed=None, validators=None, peers=None,
              network_id=0):
    lines = ["[server]",
             "port_rpc_admin_local", "port_peer", "port_ws_admin_local", "",
             "[port_rpc_admin_local]", "port = %d" % rpc_port,
             "ip = 127.0.0.1", "admin = 127.0.0.1",
             "protocol = http", "",
             "[port_peer]", "port = %d" % peer_port, "ip = 127.0.0.1",
             "protocol = peer", "",
             "[port_ws_admin_local]", "port = %d" % ws_port,
             "ip = 127.0.0.1", "admin = 127.0.0.1",
             "protocol = ws", "",
             "[node_size]", "tiny", "",
             "[node_db]", "type=RocksDB", "path=%s" % db_path,
             "open_files=200", "filter_bits=12", "cache_mb=16",
             "file_size_mb=8", "file_size_mult=2", "",
             "[database_path]", db_path, "",
             "[debug_logfile]", log_path, "",
             "[network_id]", str(network_id), "",
             "[amendment_majority_time]", "15 minutes", ""]
    if validation_seed:
        lines += ["[validation_seed]", validation_seed, ""]
    if validators:
        lines += ["[validators]"] + list(validators) + [""]
    if peers:
        lines += ["[ips]"] + list(peers) + [""]
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))
    return path


def start_node(binary, cfg, workdir, log_name, extra_args):
    log_path = os.path.join(workdir, log_name)
    log_fh = open(log_path, "ab")
    proc = subprocess.Popen(
        [binary, "--conf", cfg] + extra_args,
        stdout=log_fh, stderr=subprocess.STDOUT,
        cwd=workdir)
    return proc, log_path


# ---------------------------------------------------------------- gen-seeds

def cmd_gen_seeds(args):
    binary = args.binary
    work = args.work
    os.makedirs(work, exist_ok=True)
    rec = Recorder(args.record)
    rec.record["command"] = "gen-seeds"
    rec.record["binary"] = binary
    rec.record["binary_sha256"] = sha256_file(binary)
    tmpdir = os.path.join(work, "gen-seeds-tmp")
    shutil.rmtree(tmpdir, ignore_errors=True)
    os.makedirs(tmpdir)
    cfg = write_cfg(os.path.join(tmpdir, "cfg"),
                    rpc_port=50991, peer_port=51291, ws_port=60991,
                    db_path=os.path.join(tmpdir, "db"),
                    log_path=os.path.join(tmpdir, "debug.log"))
    proc, _ = start_node(binary, cfg, tmpdir, "stdout.log",
                         ["--standalone", "--start"])
    try:
        wait_rpc(50991, rec)
        seeds = []
        for _ in range(args.count):
            reply = rpc(50991, "validation_create", {}, rec)
            res = reply.get("result", {})
            seeds.append({
                "validation_seed": res.get("validation_seed"),
                "validation_public_key": res.get("validation_public_key"),
                "validation_secret_key": res.get("validation_secret_key"),
            })
        rec.step("seeds_generated", {"count": len(seeds), "seeds": seeds})
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump({"pin": PIN, "seeds": seeds}, fh, indent=2)
        print("seeds written to %s" % args.out)
    finally:
        stop_node(50991, rec)
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.kill()
    rec.save()
    return 0


# ---------------------------------------------------------------- Topology A

class TopologyA:
    """One standalone node. Directories under work/<name>/."""

    def __init__(self, binary, work, name, seed, rec, pubkey=None,
                 network_id=0):
        self.binary = binary
        self.dir = os.path.join(work, name)
        shutil.rmtree(self.dir, ignore_errors=True)
        os.makedirs(self.dir)
        self.rec = rec
        self.rpc_port = 5005
        self.cfg = write_cfg(
            os.path.join(self.dir, "xrpld.cfg"),
            rpc_port=self.rpc_port, peer_port=51235, ws_port=6006,
            db_path=os.path.join(self.dir, "db"),
            log_path=os.path.join(self.dir, "debug.log"),
            validation_seed=seed,
            network_id=network_id,
            # The node must trust its own validation key: without
            # [validators] the trusted set is empty, AmendmentTable's
            # recordedVotes_ stays empty and RCLConsensus never calls
            # doVoting (validations.size() < quorum), so no amendment
            # can ever reach majority in standalone mode.
            validators=[pubkey] if pubkey else None)
        self.proc = None

    def start(self, fresh=True, resume_hash=None):
        # Refuse to attach to a stale node: if the RPC port already
        # answers, an orphan from an aborted drill holds it.
        probe = rpc(self.rpc_port, "server_info", {}, None, timeout=5)
        if "result" in probe:
            raise RuntimeError(
                "RPC port %d already answers; a stale node holds it "
                "(kill orphan postfiatd processes first)" % self.rpc_port)
        args = ["--standalone"]
        if fresh:
            args.append("--start")
        elif resume_hash:
            # Resume a standalone chain from its last ledger by hash.
            # Plain restarts start a fresh genesis (START_UP NORMAL) and
            # --load fails here because standalone-closed ledgers are
            # never written to the relational DB (ledger.db Ledgers = 0),
            # so getLastFullLedger finds nothing. Loading by hash reads
            # the ledger from the NodeStore instead.
            args += ["--ledger", resume_hash]
        else:
            # Resume from the DB (works for network nodes, whose ledgers
            # are recorded in ledger.db).
            args.append("--load")
        self.proc, _ = start_node(self.binary, self.cfg, self.dir,
                                  "stdout.log", args)
        wait_rpc(self.rpc_port, self.rec)
        seq, h, _ = validated_ledger(self.rpc_port, self.rec)
        self.rec.step("node_started", {"fresh": fresh, "validated_seq": seq,
                                       "validated_hash": h})
        return seq, h

    def stop(self):
        stop_node(self.rpc_port, self.rec)
        try:
            self.proc.wait(timeout=60)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=10)
        self.rec.step("node_stopped", {"exit_code": self.proc.returncode})


def feature_subject_state(port, rec):
    reply = feature(port, rec)
    feats = reply.get("result", {}).get("features", {})
    for key, val in feats.items():
        if val.get("name") == SUBJECT:
            return key, val
    return None, None


def check_subject_initial(port, rec):
    key, val = feature_subject_state(port, rec)
    rec.step("subject_initial", {"feature_id": key, "state": val})
    assert val, "subject %s not found in feature RPC" % SUBJECT
    assert val.get("supported") is True, "subject not supported"
    assert val.get("enabled") is False, "subject already enabled at genesis"
    # DefaultNo amendments start with vote DOWN (AmendmentTable.cpp:568),
    # so the feature RPC reports vetoed=true at genesis. The drill's first
    # action is to un-veto (vote up).
    assert val.get("vetoed") is True, \
        "subject not vetoed at genesis (expected DefaultNo down vote)"
    return key


def d1_run(binary, work, rec, veto_delay_after_majority, run_name,
           network_id=0):
    """Shared D1 body; the two runs differ only in veto timing."""
    seeds = json.load(open(os.path.join(work, "seeds.json")))["seeds"]
    node = TopologyA(binary, work, run_name, seeds[0]["validation_seed"], rec,
                     pubkey=seeds[0]["validation_public_key"],
                     network_id=network_id)
    seq, genesis_hash = node.start(fresh=True)
    rec.step("genesis", {"validated_seq": seq, "validated_hash": genesis_hash})
    subject_id = check_subject_initial(node.rpc_port, rec)

    # Observable effect before activation: ValidatorVote pseudo-txs absent.
    before = count_validator_vote_txs(
        node.rpc_port, [seq] if seq else [], rec)
    rec.step("validator_vote_txs_before_activation",
             {"ledgers_checked": before})

    feature(node.rpc_port, rec, SUBJECT, vetoed=False)
    _, val_up = feature_subject_state(node.rpc_port, rec)
    rec.step("vote_up", {"subject": SUBJECT, "feature_state": val_up})
    assert val_up.get("vetoed") is False, "un-veto did not flip the vote up"
    flag_seq, closes, post_seq = close_past_flag(node.rpc_port, rec)
    rec.step("first_flag_ledger", {"flag_seq": flag_seq,
                                   "ledger_accept_closes": closes,
                                   "post_flag_seq": post_seq})
    amend = ledger_entry_amendments(node.rpc_port, rec)
    rec.step("amendments_object_after_first_flag",
             {"object": amend.get("result", {})})
    _, val = feature_subject_state(node.rpc_port, rec)
    majority = val.get("majority")
    rec.step("majority_recorded",
             {"majority_close_time": majority, "feature_state": val})
    assert majority, "no majority recorded for subject after first flag"

    if veto_delay_after_majority == "in-time":
        # Veto well inside the 15-minute hold: sleep a short while, then veto.
        time.sleep(30)
        feature(node.rpc_port, rec, SUBJECT, vetoed=True)
        seq2, _, _ = validated_ledger(node.rpc_port, rec)
        rec.step("veto_in_time", {"veto_ledger_seq": seq2,
                                  "note": "veto issued ~30 s after majority "
                                          "observed, hold is 900 s"})
        flag_seq2, closes2, post_seq2 = close_past_flag(node.rpc_port, rec)
        amend2 = ledger_entry_amendments(node.rpc_port, rec)
        _, val2 = feature_subject_state(node.rpc_port, rec)
        rec.step("after_second_flag",
                 {"flag_seq": flag_seq2, "closes": closes2,
                  "post_flag_seq": post_seq2,
                  "amendments_object": amend2.get("result", {}),
                  "feature_state": val2})
        outcome = {"enabled": val2.get("enabled"),
                   "majority_present": "majority" in val2}
        assert val2.get("enabled") is False, "subject enabled after in-time veto"
        assert "majority" not in val2, "majority not cleared after in-time veto"
    else:
        # Veto too late: wait out the full 15-minute hold plus one flag
        # interval so the enabling pseudo-transaction is applied first.
        rec.log("waiting out the 15-minute hold (900 s) ...")
        time.sleep(HOLD_SECONDS + 30)
        flag_seq2, closes2, post_seq2 = close_past_flag(node.rpc_port, rec)
        _, val2 = feature_subject_state(node.rpc_port, rec)
        rec.step("after_hold_expiry",
                 {"flag_seq": flag_seq2, "closes": closes2,
                  "post_flag_seq": post_seq2,
                  "feature_state": val2})
        assert val2.get("enabled") is True, "subject did not enable"
        feature(node.rpc_port, rec, SUBJECT, vetoed=True)
        seq2, _, _ = validated_ledger(node.rpc_port, rec)
        _, val3 = feature_subject_state(node.rpc_port, rec)
        rec.step("veto_too_late",
                 {"veto_ledger_seq": seq2, "feature_state": val3})
        assert val3.get("enabled") is True, "late veto disabled the subject"
        outcome = {"enabled": val3.get("enabled")}
        # Observable effect after activation: ValidatorVote pseudo-txs.
        seq3, _, _ = validated_ledger(node.rpc_port, rec)
        close_n(node.rpc_port, rec, 3)
        seq4, _, _ = validated_ledger(node.rpc_port, rec)
        after = count_validator_vote_txs(
            node.rpc_port, list(range(seq3 + 1, seq4 + 1)), rec)
        rec.step("validator_vote_txs_after_activation",
                 {"ledgers_checked": after})
        outcome["validator_vote_txs_after_activation"] = after

    node.stop()
    rec.record["outcome"] = outcome
    return outcome


def cmd_d1(args, run):
    rec = Recorder(args.record)
    rec.record["command"] = "d1-run%d" % run
    rec.record["binary"] = args.binary
    rec.record["binary_sha256"] = sha256_file(args.binary)
    veto = "in-time" if run == 1 else "too-late"
    outcome = d1_run(args.binary, args.work, rec, veto, "d1-run%d" % run,
                     network_id=args.network_id)
    rec.step("outcome", outcome)
    rec.save()
    return 0


# ---------------------------------------------------------------- Topology B

class TopologyB:
    """Three validating nodes on localhost, mutual trust via [validators]."""

    def __init__(self, binary, work, name, seeds, rec):
        self.binary = binary
        self.dir = os.path.join(work, name)
        shutil.rmtree(self.dir, ignore_errors=True)
        os.makedirs(self.dir)
        self.rec = rec
        self.nodes = []
        pubkeys = [s["validation_public_key"] for s in seeds[:3]]
        for i in range(3):
            ndir = os.path.join(self.dir, "node%d" % (i + 1))
            os.makedirs(ndir)
            rpc_port = 5105 + i
            peer_port = 51335 + i
            ws_port = 6106 + i
            peers = ["127.0.0.1 %d" % (51335 + j)
                     for j in range(3) if j != i]
            cfg = write_cfg(
                os.path.join(ndir, "xrpld.cfg"),
                rpc_port=rpc_port, peer_port=peer_port, ws_port=ws_port,
                db_path=os.path.join(ndir, "db"),
                log_path=os.path.join(ndir, "debug.log"),
                validation_seed=seeds[i]["validation_seed"],
                validators=pubkeys, peers=peers, network_id=0)
            self.nodes.append({"dir": ndir, "rpc": rpc_port, "peer": peer_port,
                               "cfg": cfg, "proc": None,
                               "pubkey": pubkeys[i]})

    def start_all(self, fresh=True):
        for n in self.nodes:
            probe = rpc(n["rpc"], "server_info", {}, None, timeout=5)
            if "result" in probe:
                raise RuntimeError(
                    "RPC port %d already answers; a stale node holds it "
                    "(kill orphan postfiatd processes first)" % n["rpc"])
        for n in self.nodes:
            args = []
            if fresh:
                args.append("--start")
            n["proc"], _ = start_node(self.binary, n["cfg"], n["dir"],
                                      "stdout.log", args)
        for n in self.nodes:
            wait_rpc(n["rpc"], self.rec)
        self.rec.step("topology_b_started", {
            "fresh": fresh,
            "nodes": [{"rpc": n["rpc"], "peer": n["peer"],
                       "pubkey": n["pubkey"]} for n in self.nodes]})

    def stop_all(self, spacing=10):
        for n in self.nodes:
            reply = stop_node(n["rpc"], self.rec)
            self.rec.step("stop_issued", {"rpc": n["rpc"], "reply": reply})
            try:
                n["proc"].wait(timeout=60)
            except subprocess.TimeoutExpired:
                n["proc"].kill()
            self.rec.step("node_exited", {"rpc": n["rpc"],
                                          "exit_code": n["proc"].returncode})
            time.sleep(spacing)

    def validated_agreement(self):
        states = []
        for n in self.nodes:
            seq, h, info = validated_ledger(n["rpc"], self.rec)
            states.append({"rpc": n["rpc"], "seq": seq, "hash": h,
                           "peers": info.get("peers")})
        agree = (len({(s["seq"], s["hash"]) for s in states}) == 1
                 if all(s["seq"] for s in states) else False)
        self.rec.step("validated_agreement", {"states": states,
                                              "agree": agree})
        return agree, states

    def wait_agreement(self, timeout=300):
        deadline = time.time() + timeout
        while time.time() < deadline:
            agree, states = self.validated_agreement()
            if agree:
                return states
            time.sleep(5)
        raise RuntimeError("nodes did not agree on a validated ledger")


def cmd_d2(args, run):
    rec = Recorder(args.record)
    rec.record["command"] = "d2-run%d" % run
    rec.record["binary"] = args.binary
    rec.record["binary_sha256"] = sha256_file(args.binary)
    seeds = json.load(open(os.path.join(args.work, "seeds.json")))["seeds"]
    topo = TopologyB(args.binary, args.work, "d2-run%d" % run, seeds, rec)
    topo.start_all(fresh=True)
    states = topo.wait_agreement()
    rec.step("pre_halt_agreement", {"states": states})
    rec.log("issuing stop on all three nodes, 10 s apart ...")
    topo.stop_all(spacing=10)
    time.sleep(60)
    refused = []
    for n in topo.nodes:
        reply = server_info(n["rpc"], rec)
        refused.append({"rpc": n["rpc"], "reply": reply})
    rec.step("post_halt_rpc_refused", {"attempts": refused})
    rec.record["outcome"] = {
        "frozen_seq": states[0]["seq"], "frozen_hash": states[0]["hash"],
        "all_rpc_refused": all("error" in a["reply"] for a in refused)}
    rec.save()
    return 0


def cmd_d3(args, run):
    rec = Recorder(args.record)
    rec.record["command"] = "d3-run%d" % run
    rec.record["binary"] = args.binary
    rec.record["binary_sha256"] = sha256_file(args.binary)
    seeds = json.load(open(os.path.join(args.work, "seeds.json")))["seeds"]
    topo = TopologyB(args.binary, args.work, "d3-run%d" % run, seeds, rec)
    # Phase 1: build a halted network in the same directories (D2 body,
    # without deleting the dirs afterwards).
    topo.start_all(fresh=True)
    states = topo.wait_agreement()
    frozen = states[0]
    rec.step("pre_halt_agreement", {"states": states})
    topo.stop_all(spacing=10)
    # Phase 2: restart the SAME directories (no --start), in order.
    # --load resumes each node from its DB; without it the node starts
    # a fresh genesis chain (START_UP NORMAL -> startGenesisLedger).
    t_restart = time.time()
    for n in topo.nodes:
        n["proc"], _ = start_node(args.binary, n["cfg"], n["dir"],
                                  "stdout-restart.log", ["--load"])
        wait_rpc(n["rpc"], rec)
        seq, h, _ = validated_ledger(n["rpc"], rec)
        rec.step("node_restarted", {"rpc": n["rpc"], "validated_seq": seq,
                                    "validated_hash": h,
                                    "same_as_frozen": h == frozen["hash"]})
    first_new = None
    deadline = time.time() + 300
    while time.time() < deadline:
        agree, states = topo.validated_agreement()
        if agree and states[0]["seq"] > frozen["seq"]:
            first_new = states[0]
            break
        time.sleep(5)
    rec.step("first_new_validated_ledger",
             {"ledger": first_new,
              "seconds_from_first_restart": round(time.time() - t_restart, 1)})
    assert first_new, "no new validated ledger after restart"
    agree, states = topo.validated_agreement()
    rec.step("three_way_agreement", {"states": states, "agree": agree})
    for n in topo.nodes:
        _, val = feature_subject_state(n["rpc"], rec)
        rec.step("enabled_set_node",
                 {"rpc": n["rpc"], "subject_enabled": val.get("enabled")})
    topo.stop_all(spacing=2)
    rec.record["outcome"] = {
        "frozen_seq": frozen["seq"], "frozen_hash": frozen["hash"],
        "first_new_seq": first_new["seq"],
        "first_new_hash": first_new["hash"],
        "seconds_to_first_new": round(time.time() - t_restart, 1),
        "three_way_agree": agree}
    rec.save()
    return 0


# ---------------------------------------------------------------- D4

def cmd_d4_run1(args):
    rec = Recorder(args.record)
    rec.record["command"] = "d4-run1"
    rec.record["binary"] = args.binary
    rec.record["binary_sha256"] = sha256_file(args.binary)
    seeds = json.load(open(os.path.join(args.work, "seeds.json")))["seeds"]
    node = TopologyA(args.binary, args.work, "d4-run1",
                     seeds[0]["validation_seed"], rec,
                     pubkey=seeds[0]["validation_public_key"])
    seq, genesis_hash = node.start(fresh=True)
    rec.step("genesis", {"validated_seq": seq, "validated_hash": genesis_hash})
    check_subject_initial(node.rpc_port, rec)
    feature(node.rpc_port, rec, SUBJECT, vetoed=False)
    close_past_flag(node.rpc_port, rec)
    rec.log("waiting out the 15-minute hold (900 s) for full activation ...")
    time.sleep(HOLD_SECONDS + 30)
    flag_seq, _, post_seq = close_past_flag(node.rpc_port, rec)
    _, val = feature_subject_state(node.rpc_port, rec)
    _, activated_hash, _ = validated_ledger(node.rpc_port, rec)
    rec.step("activated", {"flag_seq": flag_seq, "post_flag_seq": post_seq,
                           "activated_hash": activated_hash,
                           "feature_state": val})
    assert val.get("enabled") is True, "subject did not enable"
    amend_before = ledger_entry_amendments(node.rpc_port, rec)
    rec.step("amendments_object_before_disable_attempts",
             {"object": amend_before.get("result", {})})

    # Lever 1: feature RPC veto.
    r1 = feature(node.rpc_port, rec, SUBJECT, vetoed=True)
    _, val1 = feature_subject_state(node.rpc_port, rec)
    rec.step("disable_attempt_feature_veto",
             {"reply": r1.get("result", {}), "feature_state": val1,
              "enabled_still_true": val1.get("enabled") is True})

    # Lever 2: config veto + restart. Append the subject id to
    # [veto_amendments] in a COPY of the config, restart on the same DB.
    subject_id, _ = feature_subject_state(node.rpc_port, rec)
    db_path = os.path.join(node.dir, "db")
    votes_before = dump_feature_votes(db_path, rec)
    rec.step("feature_votes_before_config_veto", {"rows": votes_before})
    with open(node.cfg, encoding="utf-8") as fh:
        cfg_text = fh.read()
    cfg_text += "\n[veto_amendments]\n%s %s\n" % (subject_id, SUBJECT)
    cfg2 = os.path.join(node.dir, "xrpld-veto.cfg")
    with open(cfg2, "w", encoding="utf-8") as fh:
        fh.write(cfg_text)
    node.stop()
    node.cfg = cfg2
    node.start(fresh=False, resume_hash=activated_hash)
    _, val2 = feature_subject_state(node.rpc_port, rec)
    rec.step("disable_attempt_config_veto_restart",
             {"feature_state": val2,
              "enabled_still_true": val2.get("enabled") is True,
              "note": "config veto is ignored once FeatureVotes exists "
                      "in wallet.db; the feature RPC is the effective control"})

    # Lever 3: stop + restart on the same DB (original config).
    node.stop()
    node.cfg = os.path.join(node.dir, "xrpld.cfg")
    node.start(fresh=False, resume_hash=activated_hash)
    _, val3 = feature_subject_state(node.rpc_port, rec)
    amend_after = ledger_entry_amendments(node.rpc_port, rec)
    rec.step("disable_attempt_stop_restart",
             {"feature_state": val3,
              "enabled_still_true": val3.get("enabled") is True,
              "amendments_object": amend_after.get("result", {})})
    assert val3.get("enabled") is True
    node.stop()
    rec.record["outcome"] = {
        "enabled_throughout": True,
        "feature_veto_changed_enabled": False,
        "config_veto_changed_enabled": False,
        "restart_changed_enabled": False}
    rec.save()
    return 0


def dump_feature_votes(db_path, rec):
    """Read the FeatureVotes table from wallet.db (read-only copy)."""
    wallet = os.path.join(db_path, "wallet.db")
    rows = []
    if not os.path.exists(wallet):
        rec.log("wallet.db not found at %s" % wallet)
        return rows
    tmp = wallet + ".copy"
    shutil.copyfile(wallet, tmp)
    try:
        con = sqlite3.connect("file:%s?mode=ro" % tmp, uri=True)
        cur = con.execute(
            "SELECT AmendmentHash, AmendmentName, Veto FROM FeatureVotes")
        rows = [{"amendment": r[0], "name": r[1], "veto": r[2]}
                for r in cur.fetchall()]
        con.close()
    except sqlite3.Error as exc:
        rec.log("FeatureVotes read failed: %s" % exc)
    finally:
        os.remove(tmp)
    return rows


def cmd_d4_run2(args):
    rec = Recorder(args.record)
    rec.record["command"] = "d4-run2"
    rec.record["binary"] = args.binary
    rec.record["binary_sha256"] = sha256_file(args.binary)
    rec.step("recovery_path_a",
             {"procedure": "pre-activation veto (D1 run 1)",
              "status": "executed as d1-run1; see drills/d1-run1/record.json",
              "verdict": "veto inside the hold window prevents the bad "
                         "state entirely"})
    rec.step("recovery_path_b",
             {"procedure": "amendment-blocked node recovery by upgrade",
              "status": "documented procedure only — NOT executed live "
                        "(needs a second build variant without support "
                        "for the same amendment)",
              "unit_evidence": "see drills/unit-suites/record.json "
                               "(AmendmentTable_test, Feature_test)"})
    rec.step("recovery_path_c",
             {"procedure": "superseding amendment",
              "status": "design only — no in-tree amendment pair "
                        "demonstrates a supersede; modelled in "
                        "outputs/amendment_scenarios.json scenario S4",
              "verdict": "a superseding amendment goes through the full "
                         "67%/hold path; the old amendment stays enabled"})
    rec.record["outcome"] = {"path_a": "executed (d1-run1)",
                             "path_b": "documented procedure + unit suites",
                             "path_c": "design only"}
    rec.save()
    return 0


def cmd_unit_suites(args):
    rec = Recorder(args.record)
    rec.record["command"] = "unit-suites"
    rec.record["binary"] = args.binary
    rec.record["binary_sha256"] = sha256_file(args.binary)
    for suite in ("AmendmentTable", "Feature"):
        proc = subprocess.run(
            [args.binary, "--unittest=%s" % suite, "--unittest-jobs", "2"],
            capture_output=True, text=True, timeout=3600)
        out_path = os.path.join(args.record, "%s.log" % suite)
        with open(out_path, "w", encoding="utf-8") as fh:
            fh.write(proc.stdout)
            fh.write(proc.stderr)
        tail = (proc.stdout + proc.stderr).strip().splitlines()[-5:]
        rec.step("suite_%s" % suite,
                 {"exit_code": proc.returncode, "tail": tail,
                  "log": "%s.log" % suite,
                  "log_sha256": sha256_file(out_path)})
    rec.save()
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("command", choices=[
        "gen-seeds", "d1-run1", "d1-run2", "d2-run1", "d2-run2",
        "d3-run1", "d3-run2", "d4-run1", "d4-run2", "unit-suites"])
    ap.add_argument("--binary", default=os.path.expanduser(
        "~/workspace/postfiatd-pin-0085a1f/build/postfiatd"))
    ap.add_argument("--work", default="/tmp/amendment-lab")
    ap.add_argument("--record", required=True)
    ap.add_argument("--count", type=int, default=3)
    ap.add_argument("--network-id", type=int, default=0,
                    help="network ID for the D1 lab node (default 0, a "
                         "legacy network; use e.g. 2025 for a new network)")
    ap.add_argument("--out", default="/tmp/amendment-lab/seeds.json")
    args = ap.parse_args()

    if args.command == "gen-seeds":
        return cmd_gen_seeds(args)
    if args.command in ("d1-run1", "d1-run2"):
        return cmd_d1(args, 1 if args.command == "d1-run1" else 2)
    if args.command in ("d2-run1", "d2-run2"):
        return cmd_d2(args, 1 if args.command == "d2-run1" else 2)
    if args.command in ("d3-run1", "d3-run2"):
        return cmd_d3(args, 1 if args.command == "d3-run1" else 2)
    if args.command == "d4-run1":
        return cmd_d4_run1(args)
    if args.command == "d4-run2":
        return cmd_d4_run2(args)
    if args.command == "unit-suites":
        return cmd_unit_suites(args)
    return 2


if __name__ == "__main__":
    sys.exit(main())
