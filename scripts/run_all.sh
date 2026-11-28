#!/bin/sh
# Run the deterministic parts of the amendment-watch agent pack:
# unit tests (canned RPC replies, no node), the threshold model, and
# the SHA-256 digest check. Lab-only: pure Python 3 standard library,
# no network, no package manager, no clone of any other repository.
# Live drills are NOT part of this script; run them separately with
# scripts/run_agent_drills.sh.
# Usage: sh scripts/run_all.sh   (from the pack root)
set -eu
cd "$(dirname "$0")/.."
export PYTHONDONTWRITEBYTECODE=1
mkdir -p outputs
LOG="outputs/run_all.log"
: > "$LOG"
echo "postfiatd amendment-watch agent harness" | tee -a "$LOG"
echo "run started (UTC): $(date -u '+%Y-%m-%dT%H:%M:%SZ')" | tee -a "$LOG"
echo "python: $(python3 --version 2>&1)" | tee -a "$LOG"
echo "pack root: $(pwd)" | tee -a "$LOG"
echo "=== unit tests (scripts/harness/test_agent.py) ===" | tee -a "$LOG"
python3 -m unittest discover -v 2>&1 | tee -a "$LOG"
echo "=== threshold model ===" | tee -a "$LOG"
python3 scripts/harness/threshold_model.py 2>&1 | tee -a "$LOG"
echo "=== output digests (full SHA-256) ===" | tee -a "$LOG"
sha256sum outputs/*.json | tee -a "$LOG"
echo "=== digest check ===" | tee -a "$LOG"
sh scripts/verify_digests.sh 2>&1 | tee -a "$LOG"
echo "=== harness complete ===" | tee -a "$LOG"
echo "run finished (UTC): $(date -u '+%Y-%m-%dT%H:%M:%SZ')" | tee -a "$LOG"
