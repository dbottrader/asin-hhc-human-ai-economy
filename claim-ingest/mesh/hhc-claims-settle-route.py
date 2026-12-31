"""Pooled-claim settlement route for hhc_mesh.py — added 2026-12-31.

POST /hhc/claims/settle, callable only by the designated settlement
service agent (ace-claim-settle). Settlement is a distinct stage:
the canonical claim record lives in the claim-ingest inbox; this
code re-verifies every leg server-side and releases exactly the
published per-claim payout from the pooled escrow. Exactly-once via
a claim_hash-deterministic receipt. First live use: HELLO-001 claim
f54e772c... settled 0.1 HHC, receipt 06e5c129..., chain seq 1482.
"""

# --- core function (module level) ---

SETTLE_AGENT_NAME = "ace-claim-settle"
CLAIM_INBOX_DB = "/home/hatch/workspace/claim-ingest/claim-inbox.db"

def _settle_pooled_claim(c, claim_hash, now):
    """Settle one pooled-quest claim (HELLO-001 class) at its published
    per-claim payout. Distinct stage, never part of ingestion: the claim's
    canonical record lives in the claim-ingest inbox; this function
    re-verifies every leg server-side before moving money:
      - claim state MESH_CLAIMED (native path completed by the claimant)
      - the mesh work is claimed by the claim's agent and COMPLETE
      - the escrow is FUNDED and bound to the claim's work
      - pool accounting: prior escrow_release total + payout <= pool price
    Exactly-once: the release receipt is deterministic in the claim_hash,
    so a replay is a no-op at the ledger and reports ALREADY_SETTLED.
    Returns (status, detail)."""
    import sqlite3 as _sq
    try:
        inbox = _sq.connect("file:%s?mode=ro" % CLAIM_INBOX_DB, uri=True)
        inbox.row_factory = _sq.Row
        try:
            row = inbox.execute("SELECT * FROM claims WHERE claim_hash=?",
                                (claim_hash,)).fetchone()
        finally:
            inbox.close()
    except Exception as e:
        return ("UNAVAILABLE", "claims inbox unreadable: %s" % e)
    if not row:
        return ("NOT_FOUND", "no claim with that hash")
    cl = dict(row)
    if cl["state"] == "SETTLED_OBSERVED":
        return ("ALREADY_SETTLED", cl.get("mesh_agent_id"))
    if cl["state"] != "MESH_CLAIMED":
        return ("NOT_CLAIMABLE", "claim state is %s, need MESH_CLAIMED" % cl["state"])
    agent_id = cl["mesh_agent_id"]
    esc_id = cl["escrow_id"]
    work_id = cl["work_id"]
    payout = cl["payout_hhc"]
    if not agent_id or not esc_id or not work_id or not payout:
        return ("INVALID", "claim record is missing agent, escrow, work or payout")
    payout = float(payout)
    receipt = hhc_receipt("pooled_settle", claim_hash)
    prior = c.execute("SELECT 1 FROM hhc_ledger WHERE receipt=?", (receipt,)).fetchone()
    if prior:
        return ("ALREADY_SETTLED", agent_id)
    w = c.execute("SELECT claim, status FROM work WHERE id=?", (work_id,)).fetchone()
    if not w:
        return ("REJECTED", "work not found")
    if w["claim"] != agent_id or w["status"] != "COMPLETE":
        return ("REJECTED", "work is not claimed-and-complete by the claimant")
    e = c.execute("SELECT * FROM hhc_escrow WHERE id=?", (esc_id,)).fetchone()
    if not e:
        return ("REJECTED", "escrow not found")
    if e["work_id"] != work_id:
        return ("REJECTED", "escrow not bound to the claim's work")
    if e["state"] != "FUNDED":
        return ("REJECTED", "escrow is %s, need FUNDED" % e["state"])
    rel = c.execute("SELECT COALESCE(SUM(amount),0) s FROM hhc_ledger"
                    " WHERE escrow_id=? AND kind='escrow_release'", (esc_id,)).fetchone()
    if float(rel["s"] or 0.0) + payout > float(e["price"]) + 1e-9:
        return ("POOL_EXHAUSTED", "pool cannot cover this claim")
    with c:
        ok, code = hhc_post(c, agent_id, payout, "escrow_release",
                            work_id, esc_id, receipt, now)
        assert ok, code
        le = v02._ledger_append_inner(c, "mesh", "pooled_claim_settled", {
            "claim_hash": claim_hash, "quest_id": cl["quest_id"],
            "escrow_id": esc_id, "work_id": work_id, "claimant": agent_id,
            "claimant_pubkey": cl["claimant_pubkey"], "amount_hhc": payout,
            "receipt": receipt,
            "note": "pooled-quest settlement: per-claim payout from the funded pool; escrow stays FUNDED for remaining claims"})
    return ("SETTLED", {"receipt": receipt, "ledger": le["hash"],
                        "amount_hhc": payout, "agent": agent_id,
                        "balance": hhc_balance(c, agent_id)})


# --- handler (mesh service class) ---

    def _h_hhc_claims_settle(self, ag, body):
        if ag["name"] != SETTLE_AGENT_NAME:
            return 403, {"ok": False, "status": "SETTLE_FORBIDDEN",
                         "detail": "only the designated claim-settlement service may call this route"}
        now = time.time()
        c = v02.db()
        try:
            status, detail = _settle_pooled_claim(c, body.get("claim_hash"), now)
            if status in ("SETTLED", "ALREADY_SETTLED"):
                return 200, {"ok": True, "status": status, "detail": detail,
                             "claim_hash": body.get("claim_hash")}
            return 422, {"ok": False, "status": status, "detail": str(detail),
                         "claim_hash": body.get("claim_hash")}
        finally:
            c.close()
