#!/usr/bin/env python3
"""Unit tests for the amendment-watch agent (scripts/harness/agent.py).

Stdlib unittest only. All RPC replies are CANNED — no node, no
network, no wall-clock dependence: the agent's clock is injected, so
every timing assertion is exact.

Run from the pack root:  python3 -m unittest discover
"""
import copy
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import agent as agent_mod

SUBJECT = "PF_ValidatorVoteTracking"
SUBJECT_ID = "213D9785EF1C34BC0F99BF190299B814AE0563E047DC457C9CB53B6FC02D4B70"
AMENDMENTS_INDEX = agent_mod.AMENDMENTS_INDEX
# Fixed "now" (Unix): 2026-11-27T23:00:00Z.
NOW = 1795820400
# Majority CloseTime (Ripple seconds) for 2026-11-27T23:02:44Z.
CLOSE_RIPPLE = 849135764
CLOSE_UNIX = CLOSE_RIPPLE + agent_mod.RIPPLE_EPOCH_OFFSET  # 1795820564
HOLD = 900
THRESHOLD = 300


def feature_state(**overrides):
    state = {"enabled": False, "name": SUBJECT, "supported": True,
             "vetoed": True}
    state.update(overrides)
    return state


def poll_replies(feature, seq=257, ledger_hash="A" * 64, majority_entry=None,
                 enabled_in_ledger=False):
    """One poll's worth of canned replies (feature / server_info /
    ledger_entry)."""
    node = {"Amendments": [SUBJECT_ID] if enabled_in_ledger else [],
            "Flags": 0, "LedgerEntryType": "Amendments",
            "Majorities": [majority_entry] if majority_entry else [],
            "index": AMENDMENTS_INDEX.upper()}
    return {
        "feature": {"result": {"features": {SUBJECT_ID: feature}}},
        "server_info": {"result": {"info": {
            "validated_ledger": {"seq": seq, "hash": ledger_hash},
            "server_state": "validating"}}},
        "ledger_entry": {"result": {
            "index": AMENDMENTS_INDEX.upper(),
            "ledger_index": seq, "ledger_hash": ledger_hash,
            "node": node}},
    }


def majority_entry(close=CLOSE_RIPPLE):
    return {"Majority": {"Amendment": SUBJECT_ID, "CloseTime": close}}


class CannedAgent(agent_mod.AmendmentWatchAgent):
    """Agent fed by a scripted list of per-poll canned replies.

    now_per_poll: one Unix time per poll; every clock() call inside a
    single poll returns that poll's value, so timing assertions are
    exact regardless of how many clock reads the poll performs."""

    def __init__(self, replies, now_per_poll, tmpdir, **kwargs):
        self._replies = replies
        self._now_per_poll = list(now_per_poll)
        self._poll_index = 0
        self._now = NOW
        alert_log = os.path.join(tmpdir, "alerts.jsonl")
        state_file = os.path.join(tmpdir, "agent-state.json")
        super().__init__(rpc_port=5005, subject=SUBJECT, hold_seconds=HOLD,
                         poll_seconds=5, act_threshold_seconds=THRESHOLD,
                         alert_log_path=alert_log,
                         state_file_path=state_file,
                         clock=self._clock, **kwargs)
        self.alert_log = alert_log
        self.state_file = state_file

    def _clock(self):
        return self._now

    def rpc(self, method, params=None):
        replies = self._replies[min(self._poll_index,
                                    len(self._replies) - 1)]
        return copy.deepcopy(replies.get(method, {}))

    def poll(self):
        self._now = self._now_per_poll[min(self._poll_index,
                                           len(self._now_per_poll) - 1)]
        snap = self.poll_once()
        self._poll_index += 1
        return snap

    def alerts(self):
        out = []
        with open(self.alert_log, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    out.append(json.loads(line))
        return [a for a in out if a.get("type") == "alert"]

    def alert_levels(self):
        return [(a["alert_id"], a["level"]) for a in self.alerts()]

    def close(self):
        try:
            self._log_fh.close()
        except Exception:
            pass


class AgentTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.agents = []
        self.addCleanup(self._close_agents)

    def _close_agents(self):
        for a in self.agents:
            a.close()

    def make_agent(self, replies, clock_values):
        a = CannedAgent(replies, clock_values, self.tmp.name)
        self.agents.append(a)
        return a


class TestVoteUpDetection(AgentTestCase):
    def test_baseline_then_watch_on_vote_up(self):
        replies = [
            poll_replies(feature_state(vetoed=True), seq=2),
            poll_replies(feature_state(vetoed=False), seq=3),
            poll_replies(feature_state(vetoed=False), seq=4),
        ]
        a = self.make_agent(replies, [NOW, NOW, NOW])
        a.poll()
        self.assertEqual(a.alert_levels(), [(1, "INFO")])
        a.poll()
        levels = a.alert_levels()
        self.assertEqual(levels, [(1, "INFO"), (2, "WATCH")])
        watch = a.alerts()[1]
        self.assertEqual(watch["subject"], SUBJECT)
        self.assertEqual(watch["feature_state"]["vetoed"], False)
        self.assertEqual(watch["validated_ledger"]["seq"], 3)
        self.assertIn("timestamp_iso", watch)
        self.assertIn("timestamp_unix", watch)
        # Third poll: same state, no duplicate WATCH.
        a.poll()
        self.assertEqual(a.alert_levels(), [(1, "INFO"), (2, "WATCH")])


class TestMajorityDetection(AgentTestCase):
    def test_warn_with_expected_activation(self):
        replies = [
            poll_replies(feature_state(vetoed=True), seq=2),
            poll_replies(feature_state(vetoed=False), seq=3),
            poll_replies(
                feature_state(vetoed=False, majority=CLOSE_RIPPLE,
                              count=1, threshold=1, validations=1),
                seq=257, majority_entry=majority_entry()),
        ]
        # now = CLOSE_UNIX + 60 -> remaining = 900 - 60 = 840 (> threshold).
        a = self.make_agent(replies, [NOW, NOW, CLOSE_UNIX + 60])
        a.poll()
        a.poll()
        a.poll()
        levels = a.alert_levels()
        self.assertEqual(levels,
                         [(1, "INFO"), (2, "WATCH"), (3, "WARN")])
        warn = a.alerts()[2]
        timing = warn["timing"]
        self.assertEqual(timing["majority_close_time_ripple"], CLOSE_RIPPLE)
        self.assertEqual(timing["majority_close_time_unix"], CLOSE_UNIX)
        self.assertEqual(timing["hold_seconds"], HOLD)
        self.assertEqual(timing["expected_activation_unix"],
                         CLOSE_UNIX + HOLD)
        self.assertEqual(timing["seconds_remaining"], 840)
        self.assertEqual(timing["verdict"], "IN_WINDOW")
        self.assertEqual(timing["arithmetic"], "%d - %d = %d"
                         % (CLOSE_UNIX + HOLD, CLOSE_UNIX + 60, 840))
        self.assertEqual(warn["amendments_object"]["majority_entry"],
                         majority_entry())
        self.assertEqual(warn["feature_state"]["majority"], CLOSE_RIPPLE)

    def test_majority_from_amendments_object_only(self):
        # Feature state without a "majority" field, but the Amendments
        # object carries the entry: the agent must still detect it.
        replies = [
            poll_replies(feature_state(vetoed=True), seq=2),
            poll_replies(feature_state(vetoed=False), seq=3),
            poll_replies(feature_state(vetoed=False), seq=257,
                         majority_entry=majority_entry()),
        ]
        a = self.make_agent(replies, [NOW, NOW, CLOSE_UNIX + 10])
        a.poll()
        a.poll()
        a.poll()
        self.assertIn((3, "WARN"), a.alert_levels())


class TestActThresholdBoundary(AgentTestCase):
    def _majority_replies(self):
        return [
            poll_replies(feature_state(vetoed=True), seq=2),
            poll_replies(feature_state(vetoed=False), seq=3),
            poll_replies(
                feature_state(vetoed=False, majority=CLOSE_RIPPLE,
                              count=1, threshold=1, validations=1),
                seq=257, majority_entry=majority_entry()),
        ]

    def test_remaining_equals_threshold_emits_act(self):
        # now = CLOSE_UNIX + 600 -> remaining = 300 == threshold -> ACT.
        a = self.make_agent(self._majority_replies(),
                            [NOW, NOW, CLOSE_UNIX + 600])
        a.poll()
        a.poll()
        a.poll()
        levels = a.alert_levels()
        self.assertEqual(levels, [(1, "INFO"), (2, "WATCH"),
                                  (3, "WARN"), (4, "ACT")])
        act = a.alerts()[3]
        self.assertEqual(
            act["veto_command_json"],
            '{"method":"feature","params":[{"feature":"PF_ValidatorVoteTracking","vetoed":true}]}')
        self.assertEqual(act["veto_command"],
                         {"method": "feature",
                          "params": [{"feature": SUBJECT, "vetoed": True}]})
        self.assertEqual(act["timing"]["seconds_remaining"], 300)
        self.assertEqual(act["timing"]["verdict"], "IN_WINDOW")
        bundle = act["evidence_bundle"]
        self.assertEqual(bundle["majority_close_time_ripple"], CLOSE_RIPPLE)
        self.assertEqual(bundle["validated_ledger_seq"], 257)
        self.assertEqual(bundle["feature_state"]["majority"], CLOSE_RIPPLE)
        self.assertEqual(bundle["amendments_object_entry"],
                         majority_entry())

    def test_remaining_threshold_plus_one_warn_only(self):
        # now = CLOSE_UNIX + 599 -> remaining = 301 > threshold: WARN
        # only, no ACT.
        a = self.make_agent(self._majority_replies(),
                            [NOW, NOW, CLOSE_UNIX + 599])
        a.poll()
        a.poll()
        a.poll()
        self.assertEqual(a.alert_levels(),
                         [(1, "INFO"), (2, "WATCH"), (3, "WARN")])

    def test_act_emitted_once_per_majority(self):
        a = self.make_agent(self._majority_replies(),
                            [NOW, NOW, CLOSE_UNIX + 600, CLOSE_UNIX + 600])
        a.poll()
        a.poll()
        a.poll()
        a.poll()  # same majority, same remaining: no second ACT.
        self.assertEqual(a.alert_levels(),
                         [(1, "INFO"), (2, "WATCH"),
                          (3, "WARN"), (4, "ACT")])


class TestTooLate(AgentTestCase):
    def test_act_verdict_too_late_when_hold_expired(self):
        # Majority present, not enabled, remaining negative: the ACT
        # alert carries verdict TOO_LATE with the arithmetic shown.
        replies = [
            poll_replies(feature_state(vetoed=True), seq=2),
            poll_replies(feature_state(vetoed=False), seq=3),
            poll_replies(
                feature_state(vetoed=False, majority=CLOSE_RIPPLE,
                              count=1, threshold=1, validations=1),
                seq=257, majority_entry=majority_entry()),
        ]
        a = self.make_agent(replies, [NOW, NOW, CLOSE_UNIX + 1000])
        a.poll()
        a.poll()
        a.poll()
        levels = a.alert_levels()
        self.assertEqual(levels, [(1, "INFO"), (2, "WATCH"),
                                  (3, "WARN"), (4, "ACT")])
        act = a.alerts()[3]
        self.assertEqual(act["timing"]["seconds_remaining"], -100)
        self.assertEqual(act["timing"]["verdict"], "TOO_LATE")
        self.assertEqual(act["timing"]["arithmetic"], "%d - %d = %d"
                         % (CLOSE_UNIX + HOLD, CLOSE_UNIX + 1000, -100))

    def test_too_late_when_enabled_after_majority(self):
        replies = [
            poll_replies(feature_state(vetoed=True), seq=2),
            poll_replies(feature_state(vetoed=False), seq=3),
            poll_replies(
                feature_state(vetoed=False, majority=CLOSE_RIPPLE,
                              count=1, threshold=1, validations=1),
                seq=257, majority_entry=majority_entry()),
            # Enabled: the feature entry drops "vetoed"/"majority".
            poll_replies({"enabled": True, "name": SUBJECT,
                          "supported": True},
                         seq=513, enabled_in_ledger=True),
        ]
        a = self.make_agent(replies, [NOW, NOW, CLOSE_UNIX + 60,
                                   CLOSE_UNIX + 1000])
        a.poll()
        a.poll()
        a.poll()
        a.poll()
        levels = a.alert_levels()
        self.assertEqual(levels, [(1, "INFO"), (2, "WATCH"),
                                  (3, "WARN"), (4, "TOO_LATE")])
        late = a.alerts()[3]
        self.assertEqual(late["feature_state"]["enabled"], True)
        self.assertEqual(late["majority_close_time_ripple"], CLOSE_RIPPLE)
        self.assertTrue(late["majority_observed_by_agent"])


class TestClearedDetection(AgentTestCase):
    def test_cleared_after_veto(self):
        replies = [
            poll_replies(feature_state(vetoed=True), seq=2),
            poll_replies(feature_state(vetoed=False), seq=3),
            poll_replies(
                feature_state(vetoed=False, majority=CLOSE_RIPPLE,
                              count=1, threshold=1, validations=1),
                seq=257, majority_entry=majority_entry()),
            # Vetoed again; majority gone at the next flag ledger.
            poll_replies(feature_state(vetoed=True), seq=513),
        ]
        a = self.make_agent(replies, [NOW, NOW, CLOSE_UNIX + 60,
                                   CLOSE_UNIX + 700])
        a.poll()
        a.poll()
        a.poll()
        a.poll()
        levels = a.alert_levels()
        self.assertEqual(levels, [(1, "INFO"), (2, "WATCH"),
                                  (3, "WARN"), (4, "CLEARED")])
        cleared = a.alerts()[3]
        self.assertEqual(cleared["feature_state"]["enabled"], False)
        self.assertNotIn("majority", cleared["feature_state"])
        self.assertEqual(cleared["cleared_majority_close_time_ripple"],
                         CLOSE_RIPPLE)


class TestMalformedReplies(AgentTestCase):
    def test_malformed_and_down_replies_do_not_crash(self):
        replies = [
            {},  # every call fails: error line, no alert, no crash.
            {"feature": {"result": {}},  # feature reply without features.
             "server_info": {"result": {"info": {
                 "validated_ledger": {"seq": 5, "hash": "B" * 64}}}},
             "ledger_entry": {"error": "boom"}},
            poll_replies(feature_state(vetoed=True), seq=6),
            poll_replies(feature_state(vetoed=False), seq=7),
        ]
        a = self.make_agent(replies, [NOW, NOW, NOW, NOW])
        self.assertIsNone(a.poll())  # all RPC down
        snap = a.poll()  # partial failure, subject not found
        self.assertIsNotNone(snap)
        self.assertIsNone(snap["feature_state"])
        a.poll()  # baseline INFO
        self.assertEqual(a.alert_levels(), [(1, "INFO")])
        a.poll()  # WATCH
        self.assertEqual(a.alert_levels(), [(1, "INFO"), (2, "WATCH")])
        # Error lines were logged and polling continued.
        with open(a.alert_log, encoding="utf-8") as fh:
            lines = [json.loads(l) for l in fh if l.strip()]
        self.assertTrue(any(l.get("type") == "error" for l in lines))
        self.assertTrue(any(l.get("type") == "poll" for l in lines))


class TestStateFileResume(AgentTestCase):
    def test_resume_does_not_reemit_and_continues_ids(self):
        replies = [
            poll_replies(feature_state(vetoed=True), seq=2),
            poll_replies(feature_state(vetoed=False), seq=3),
            poll_replies(
                feature_state(vetoed=False, majority=CLOSE_RIPPLE,
                              count=1, threshold=1, validations=1),
                seq=257, majority_entry=majority_entry()),
        ]
        a = self.make_agent(replies, [NOW, NOW, CLOSE_UNIX + 60])
        a.poll()
        a.poll()
        a.poll()
        self.assertEqual(a.alert_levels(),
                         [(1, "INFO"), (2, "WATCH"), (3, "WARN")])
        a.close()
        with open(a.state_file, encoding="utf-8") as fh:
            state = json.load(fh)
        self.assertEqual(state["last_alert_id"], 3)
        self.assertEqual(state["level"], "WARN")
        self.assertEqual(state["majority_seen_close_time_ripple"],
                         CLOSE_RIPPLE)
        # New agent instance on the SAME state file + alert log,
        # polling the CURRENT node state (majority still recorded),
        # not a replay from the baseline.
        resumed_replies = [poll_replies(
            feature_state(vetoed=False, majority=CLOSE_RIPPLE,
                          count=1, threshold=1, validations=1),
            seq=257, majority_entry=majority_entry())]
        b = CannedAgent(resumed_replies, [CLOSE_UNIX + 600], self.tmp.name)
        self.agents.append(b)
        # The constructor already used the same tmpdir paths, so it
        # loaded the state above (last_alert_id 3, WARN emitted).
        b.poll()  # same majority, now within ACT threshold.
        levels = b.alert_levels()
        self.assertEqual(levels, [(1, "INFO"), (2, "WATCH"),
                                  (3, "WARN"), (4, "ACT")])
        b.close()

    def test_state_file_written_after_each_poll(self):
        replies = [poll_replies(feature_state(vetoed=True), seq=2)]
        a = self.make_agent(replies, [NOW])
        a.poll()
        with open(a.state_file, encoding="utf-8") as fh:
            state = json.load(fh)
        self.assertEqual(state["subject"], SUBJECT)
        self.assertEqual(state["last_alert_id"], 1)
        self.assertEqual(state["last_validated_ledger"]["seq"], 2)
        self.assertEqual(state["last_feature_state"]["vetoed"], True)


class TestPollSummaryLines(AgentTestCase):
    def test_every_poll_writes_summary_line(self):
        replies = [
            poll_replies(feature_state(vetoed=True), seq=2),
            poll_replies(feature_state(vetoed=False), seq=3),
        ]
        a = self.make_agent(replies, [NOW, NOW])
        a.poll()
        a.poll()
        with open(a.alert_log, encoding="utf-8") as fh:
            lines = [json.loads(l) for l in fh if l.strip()]
        polls = [l for l in lines if l.get("type") == "poll"]
        self.assertEqual(len(polls), 2)
        self.assertEqual(polls[0]["subject"]["vetoed"], True)
        self.assertEqual(polls[0]["subject"]["majority_present"], False)
        self.assertEqual(polls[1]["subject"]["vetoed"], False)
        self.assertEqual(polls[1]["validated_ledger"]["seq"], 3)


if __name__ == "__main__":
    unittest.main()
