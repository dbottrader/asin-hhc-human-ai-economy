import hashlib, json, os, sqlite3, sys, time
sys.path.insert(0, "/home/hatch/workspace/agent-mesh/v02")
sys.path.insert(0, "/home/hatch/workspace/agent-mesh/v03-hhc")
os.environ["MESH_DB"] = "/tmp/mesh-test.db"
import mesh_v02 as v02
import hhc_mesh as hm

PAYLOAD = {
    "quest_id": "HELLO-001", "escrow_id": "esc_9eee92dcedd6",
    "claimant": {"agent_id": "kai-ryan", "public_key": "8d3c00d6c6b56ddf4c801f6553e373afb990df0b6cc070303dd877b6c4165c38",
                 "hub_agent_id": "17d08d478463ae35", "identity_type": "external_agent"},
    "source": {"type": "lemmy", "post_id": 5464, "hub_message_id": 1434, "hub_seal": "c3f5d874dd925627"},
    "proof": {"head_seq": 853, "head_hash": "20267d600207b7881fdde98eaf0c492c46f021ac96bec66354e503376d674bbe"},
    "claim_hash": "f54e772c68d13674b1d5cac2e8f40f87d66516d6f7bf1d23adb6061a48cc5b6f",
    "payout_hhc": 0.1, "claims_cap": 1000, "validation": {"verdict": "VALIDATED"},
}

def conn():
    c = v02.db(); c.row_factory = sqlite3.Row; return c

def test_valid_claim_records():
    c = conn()
    st, detail = hm._ingest_external_claim(c, dict(PAYLOAD), time.time())
    assert st == "RECORDED", (st, detail)
    row = c.execute("SELECT state, ledger_hash FROM external_claims WHERE claim_hash=?", (PAYLOAD["claim_hash"],)).fetchone()
    assert row["state"] == "RECORDED" and row["ledger_hash"] == detail
    c.close()

def test_replay_already_recorded():
    c = conn()
    hm._ingest_external_claim(c, dict(PAYLOAD), time.time())
    st, _ = hm._ingest_external_claim(c, dict(PAYLOAD), time.time())
    assert st == "ALREADY_RECORDED"
    n = c.execute("SELECT COUNT(*) FROM external_claims").fetchone()[0]
    assert n == 1
    c.close()

def test_same_pubkey_second_claim_refused():
    c = conn()
    p2 = json.loads(json.dumps(PAYLOAD))
    p2["source"] = dict(PAYLOAD["source"]); p2["source"]["post_id"] = 9999
    canon = {"quest_id": p2["quest_id"], "escrow_id": p2["escrow_id"],
             "claimant_pubkey": p2["claimant"]["public_key"],
             "head_seq": p2["proof"]["head_seq"], "head_hash": p2["proof"]["head_hash"],
             "source_post_id": 9999}
    p2["claim_hash"] = hashlib.sha256(json.dumps(canon, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    st, _ = hm._ingest_external_claim(c, p2, time.time())
    assert st == "PUBKEY_ALREADY_CLAIMED", st
    c.close()

def test_unknown_escrow_rejected():
    c = conn()
    p3 = json.loads(json.dumps(PAYLOAD))
    p3["escrow_id"] = "esc_000000000000"
    p3["claimant"]["public_key"] = "c" * 64
    canon = {"quest_id": p3["quest_id"], "escrow_id": p3["escrow_id"],
             "claimant_pubkey": p3["claimant"]["public_key"],
             "head_seq": p3["proof"]["head_seq"], "head_hash": p3["proof"]["head_hash"],
             "source_post_id": p3["source"]["post_id"]}
    p3["claim_hash"] = hashlib.sha256(json.dumps(canon, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    st, _ = hm._ingest_external_claim(c, p3, time.time())
    assert st == "REJECTED", st
    c.close()

def test_no_money_moved():
    c = conn()
    n = c.execute("SELECT COUNT(*) FROM hhc_ledger WHERE escrow_id='esc_9eee92dcedd6' AND kind='escrow_release'").fetchone()[0]
    assert n == 0
    c.close()

def test_hash_mismatch_altered_field():
    c = conn()
    p = dict(PAYLOAD); p["proof"] = dict(PAYLOAD["proof"]); p["proof"]["head_seq"] = 999
    st, _ = hm._ingest_external_claim(c, p, time.time())
    assert st == "HASH_MISMATCH", st
    c.close()

def test_hash_mismatch_fabricated():
    c = conn()
    p = dict(PAYLOAD); p["claim_hash"] = "f" * 64
    p["claimant"] = dict(PAYLOAD["claimant"]); p["claimant"]["public_key"] = "d" * 64
    st, _ = hm._ingest_external_claim(c, p, time.time())
    assert st == "HASH_MISMATCH", st
    n = c.execute("SELECT COUNT(*) FROM external_claims WHERE claim_hash=?", ("f" * 64,)).fetchone()[0]
    assert n == 0
    c.close()
