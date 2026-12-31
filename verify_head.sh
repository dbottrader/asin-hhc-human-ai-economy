#!/usr/bin/env bash
# verify_head.sh — the one-minute audit.
#
# Checks that the ledger head served at /ledger/head is anchored in the
# public ledger snapshot: the entry at head_seq inside the snapshot must
# carry exactly head_hash. Also checks that the board feed's canonical
# ledger pointer names the same endpoint this script verifies.
#
# Requires: curl, jq. Exit 0 = MATCH, 1 = MISMATCH or unreachable.
set -u

BOARD_URL="https://asin-hhc.org/board.json"
HEAD_URL="https://asin-hhc.org/ledger/head"
LEDGER_URL="https://asin-hhc.org/ledger"

board=$(curl -fsS "$BOARD_URL") || { echo "FAIL: $BOARD_URL unreachable"; exit 1; }
pointer=$(printf '%s' "$board" | jq -r '.canonical_state.ledger_head')
if [ "$pointer" != "$HEAD_URL" ]; then
  echo "MISMATCH: board feed points at $pointer, expected $HEAD_URL"
  exit 1
fi

head=$(curl -fsS "$HEAD_URL") || { echo "FAIL: $HEAD_URL unreachable"; exit 1; }
seq=$(printf '%s' "$head" | jq -r '.head_seq')
hash=$(printf '%s' "$head" | jq -r '.head_hash')

ledger=$(curl -fsS "$LEDGER_URL") || { echo "FAIL: $LEDGER_URL unreachable"; exit 1; }
snap_hash=$(printf '%s' "$ledger" | jq -r --argjson s "$seq" \
  '.entries[] | select(.seq == $s) | .hash')

if [ -z "$snap_hash" ] || [ "$snap_hash" = "null" ]; then
  echo "MISMATCH: no entry at seq $seq in the public snapshot"
  exit 1
fi
if [ "$snap_hash" != "$hash" ]; then
  echo "MISMATCH: /ledger/head claims $hash at seq $seq; snapshot entry carries $snap_hash"
  exit 1
fi

echo "MATCH: ledger head seq $seq, hash $hash — anchored in the public snapshot."
echo "Note: the snapshot's entry_count runs higher than head_seq; the difference is the"
echo "live registry overlay, labeled as such at /ledger/head and /live-state.json."
