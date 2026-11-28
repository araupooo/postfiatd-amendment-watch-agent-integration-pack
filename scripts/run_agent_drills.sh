#!/bin/sh
# Run the amendment-watch agent live drills (4 scenarios x 2 runs).
# Live lab work: starts the reference postfiatd build, runs the agent
# against it, and records every step unedited. Wall clock is roughly
# 100 minutes for all 8 drills (the veto-too-late runs each wait out
# the full 15-minute hold). Lab runtime directories live OUTSIDE the
# pack, under <task-dir>/lab/ (default); drill records land in
# pack/drills/<scenario>-run<N>/.
#
# Usage: sh scripts/run_agent_drills.sh   (from the pack root)
#   BINARY=/path/to/postfiatd WORK=/path/to/lab sh scripts/run_agent_drills.sh
set -eu
cd "$(dirname "$0")/.."
export PYTHONDONTWRITEBYTECODE=1
BINARY="${BINARY:-$HOME/workspace/postfiatd-pin-0085a1f/build/postfiatd}"
WORK="${WORK:-$(cd .. && pwd)/lab}"
echo "=== amendment-watch agent drills ==="
echo "binary: $BINARY"
echo "binary sha256: $(sha256sum "$BINARY" | cut -d' ' -f1)"
echo "lab work dir: $WORK"
echo "records: $(pwd)/drills"
mkdir -p "$WORK"
echo "=== gen-seeds ==="
python3 scripts/harness/agent_drills.py gen-seeds \
  --binary "$BINARY" --work "$WORK" --record drills/gen-seeds
for drill in vote-up-run1 vote-up-run2 \
             majority-run1 majority-run2 \
             veto-in-time-run1 veto-in-time-run2 \
             veto-too-late-run1 veto-too-late-run2; do
  echo "=== $drill ==="
  python3 scripts/harness/agent_drills.py "$drill" \
    --binary "$BINARY" --work "$WORK" --record "drills/$drill"
  echo "=== $drill done ==="
done
echo "=== all 8 agent drills complete ==="
