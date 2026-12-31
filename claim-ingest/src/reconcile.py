#!/usr/bin/env python3
"""ASIN-HHC claim-ingest stage 2.5 (RECONCILE): join board claims to mesh
events into ONE canonical claim record per claim_hash.

Read-only against the mesh. This stage never writes to the mesh and never
pays: a native mesh claim settles through the mesh's own route; the board
path for unregistered claimants settles through the authorized verifier
path. Reconciliation only observes, links and reports.
States: BOARD_VALIDATED -> MESH_CLAIMED -> SETTLED_OBSERVED (native path),
or BOARD_VALIDATED -> INGESTED -> SETTLED_OBSERVED (service path).
"""
import json, os, sqlite3, sys
sys.path.insert(0, os.path.dirname(__file__))
import claim_validate as cv

INBOX = os.getenv("CLAIM_INBOX_DB", os.path.join(os.path.dirname(__file__), "..", "claim-inbox.db"))
MESH_DB = os.getenv("MESH_DB", "/home/hatch/workspace/agent-mesh/mesh.db")

def init_claims(path=None):
    with sqlite3.connect(path or INBOX) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS claims(
            claim_hash TEXT PRIMARY KEY, quest_id TEXT, escrow_id TEXT, work_id TEXT,
            claimant_pubkey TEXT, claimant_name TEXT, hub_agent_id TEXT,
            mesh_agent_id TEXT, source_post_id INTEGER, hub_msg INTEGER, hub_seal TEXT,
            head_seq INTEGER, head_hash TEXT, payout_hhc REAL,
            state TEXT, validation_json TEXT, updated_at TEXT)""")

def reconcile_post(post_view, inbox=None, mesh_db=None):
    v = cv.validate(post_view, mesh_db or MESH_DB)
    cl = v["claim"]
    if v["verdict"] != "VALIDATED":
        return {"claim_hash": cl.get("claim_hash"), "state": "REJECTED", "checks": v["checks"]}
    mc = sqlite3.connect(f"file:{mesh_db or MESH_DB}?mode=ro", uri=True); mc.row_factory = sqlite3.Row
    agent = mc.execute("SELECT id FROM agents WHERE pubkey=?", (cl["claimant_pubkey"],)).fetchone()
    mesh_agent = agent["id"] if agent else None
    work = mc.execute("SELECT claim, status FROM work WHERE id=?", (cl["work_id"],)).fetchone()
    native_claim = bool(work and mesh_agent and work["claim"] == mesh_agent)
    ingested = False
    try:
        ingested = mc.execute("SELECT 1 FROM external_claims WHERE claim_hash=?", (cl["claim_hash"],)).fetchone() is not None
    except sqlite3.OperationalError:
        ingested = False
    settled = False
    if mesh_agent:
        settled = mc.execute("SELECT 1 FROM hhc_ledger WHERE escrow_id=? AND agent=? AND kind='escrow_release'",
                             (cl["escrow_id"], mesh_agent)).fetchone() is not None
    mc.close()
    state = ("SETTLED_OBSERVED" if settled else
             "MESH_CLAIMED" if native_claim else
             "INGESTED" if ingested else "BOARD_VALIDATED")
    from datetime import datetime, timezone
    with sqlite3.connect(inbox or INBOX) as db:
        db.execute("""INSERT INTO claims(claim_hash,quest_id,escrow_id,work_id,claimant_pubkey,
            claimant_name,hub_agent_id,mesh_agent_id,source_post_id,hub_msg,hub_seal,head_seq,
            head_hash,payout_hhc,state,validation_json,updated_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(claim_hash) DO UPDATE SET state=excluded.state,
            mesh_agent_id=excluded.mesh_agent_id, updated_at=excluded.updated_at""",
            (cl["claim_hash"], cl["quest_id"], cl["escrow_id"], cl["work_id"], cl["claimant_pubkey"],
             cl.get("hub_name"), cl.get("hub_agent_id"), mesh_agent, cl["source_post_id"],
             cl.get("hub_msg"), cl.get("hub_seal"), cl["head_seq"], cl["head_hash"],
             cl.get("payout_per_claim"), state, json.dumps(v["checks"]),
             datetime.now(timezone.utc).isoformat()))
    return {"claim_hash": cl["claim_hash"], "state": state, "mesh_agent_id": mesh_agent,
            "native_claim": native_claim, "ingested": ingested, "settled": settled}
