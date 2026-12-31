#!/usr/bin/env python3
"""ASIN-HHC claim-ingest pipeline: DETECT -> VALIDATE -> RECONCILE -> INGEST.

Standing loop (systemd: claim-ingest.service). Each cycle:
  1. Poll the Lemmy claim board into the durable inbox (board_listener).
  2. For every inbox post that parses as a claim: validate (claim_validate)
     and reconcile into the canonical claims table (reconcile).
  3. INGEST rule: a VALIDATED claim is submitted to the mesh ingestion route
     ONLY when the claimant has no mesh agent of their own (board-only
     claimant). A claimant WITH a mesh agent takes the native mesh path;
     the pipeline observes and reconciles, never substitutes for them.
  4. Settlement is never performed here. A recorded claim proceeds through
     the existing verifier/settlement path as a separate stage.

Credentials for the mesh ingestion route live in ../ingest.env (mode 600).
"""
import hashlib, hmac, json, os, sqlite3, sys, time
import urllib.error, urllib.request, uuid
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import board_listener as bl
import claim_validate as cv
import reconcile as rc

ENV_PATH = os.path.join(HERE, "..", "ingest.env")
HHC_BASE = os.getenv("HHC_BASE", "http://127.0.0.1:8221")
POLL_SECONDS = int(os.getenv("PIPELINE_POLL_SECONDS", "60"))

def log(msg):
    print(f"[{datetime.now(timezone.utc).isoformat()}] {msg}", flush=True)

def load_env():
    env = {}
    with open(ENV_PATH) as f:
        for line in f:
            line = line.strip()
            if "=" in line:
                k, v = line.split("=", 1)
                env[k] = v
    return env

def ingest_claim(env, claim, validation_checks):
    payload = {
        "quest_id": claim["quest_id"], "escrow_id": claim["escrow_id"],
        "claimant": {"agent_id": claim.get("hub_name"), "public_key": claim["claimant_pubkey"],
                     "hub_agent_id": claim.get("hub_agent_id"), "identity_type": "external_agent"},
        "source": {"type": "lemmy", "post_id": claim["source_post_id"],
                   "hub_message_id": claim.get("hub_msg"), "hub_seal": claim.get("hub_seal")},
        "proof": {"head_seq": claim["head_seq"], "head_hash": claim["head_hash"]},
        "claim_hash": claim["claim_hash"], "payout_hhc": claim.get("payout_per_claim"),
        "claims_cap": claim.get("claims_cap"), "validation": validation_checks,
    }
    raw = json.dumps(payload).encode()
    path = "/hhc/claims/ingest"
    token = env["INGEST_TOKEN"]
    req = urllib.request.Request(HHC_BASE + path, data=raw, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Authorization", "Bearer " + token)
    ts = str(int(time.time())); nonce = uuid.uuid4().hex
    msg = "mesh-pop-v1\nPOST\n%s\n%s\n%s\n%s" % (path, ts, nonce, hashlib.sha256(raw).hexdigest())
    req.add_header("X-PoP-Timestamp", ts); req.add_header("X-PoP-Nonce", nonce)
    req.add_header("X-PoP-Signature", hmac.new(token.encode(), msg.encode(), hashlib.sha256).hexdigest())
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read())
        except Exception:
            return e.code, {}

def cycle(env):
    new_posts = bl.poll_once()
    if new_posts:
        log(f"board: {new_posts} new post(s)")
    conn = sqlite3.connect(bl.DB_PATH)
    rows = conn.execute("SELECT payload_json FROM source_events WHERE source='lemmy'").fetchall()
    conn.close()
    for (payload_json,) in rows:
        post_view = json.loads(payload_json)
        body = (post_view["post"].get("body") or "")
        if not cv.parse_claim(body)["quest_id"]:
            continue  # not a claim post
        result = rc.reconcile_post(post_view)
        if result["state"] == "BOARD_VALIDATED" and not result["mesh_agent_id"]:
            v = cv.validate(post_view)
            st, resp = ingest_claim(env, v["claim"], v["checks"])
            log(f"ingest {result['claim_hash'][:12]}: HTTP {st} {resp.get('status')}")
            rc.reconcile_post(post_view)  # refresh state -> INGESTED
        elif result["state"] in ("MESH_CLAIMED", "SETTLED_OBSERVED"):
            log(f"claim {result['claim_hash'][:12]}: {result['state']}")

def main():
    bl.init_db(); rc.init_claims()
    env = load_env()
    log("claim-ingest pipeline started")
    while True:
        try:
            cycle(env)
        except Exception as exc:
            log(f"cycle failed (will retry): {exc}")
        time.sleep(POLL_SECONDS)

if __name__ == "__main__":
    main()
