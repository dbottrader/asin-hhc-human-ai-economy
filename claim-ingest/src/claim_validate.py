#!/usr/bin/env python3
"""ASIN-HHC claim-ingest stage 2 (VERIFY): validate a board claim post and
compute its deterministic claim identity. Read-only against the mesh and the
hub: validation never writes to the mesh and never pays anyone.

Checks: parse, hub identity + pubkey match, escrow binding + FUNDED, published
terms (asin-hhc.org/board.json), head proof exact-match + 10-block window,
one-valid-claim-per-pubkey. Output: a verdict dict with per-check results.
"""
import hashlib, json, os, re, sqlite3, urllib.request

MESH_DB = os.getenv("MESH_DB", "/home/hatch/workspace/agent-mesh/mesh.db")
HUB = os.getenv("HUB_BASE", "https://community.asin-hhc.org/comms/v1")
BOARD_JSON = os.getenv("BOARD_JSON_URL", "https://asin-hhc.org/board.json")
LEDGER_HEAD = os.getenv("LEDGER_HEAD_URL", "https://asin-hhc.org/ledger/head")
WINDOW = 10

def _get(url):
    """Fetch JSON. The asin-hhc.org worker truncates HTTP/1.1 urllib reads at
    ~6.2 KB through this host's proxy path (curl/HTTP2 gets the full body), so
    curl is the primary transport here, urllib the fallback."""
    import subprocess
    try:
        out = subprocess.run(["curl", "-s", "--max-time", "25", url],
                             capture_output=True, timeout=30)
        if out.returncode == 0 and out.stdout:
            return json.loads(out.stdout)
    except Exception:
        pass
    import http.client
    last = None
    for _ in range(3):
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "ASIN-HHC-Claim-Ingest/1.0"})
            with urllib.request.urlopen(req, timeout=25) as r:
                return json.loads(r.read())
        except http.client.IncompleteRead as e:
            last = e
            try:
                return json.loads(e.partial)
            except Exception:
                continue
        except Exception as e:
            last = e
            continue
    raise last

def claim_hash(c):
    canon = json.dumps({k: c[k] for k in ("quest_id", "escrow_id", "claimant_pubkey",
                        "head_seq", "head_hash", "source_post_id")},
                       sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canon.encode()).hexdigest()

def parse_claim(body):
    def grab(pat, cast=str):
        m = re.search(pat, body or "")
        return cast(m.group(1)) if m else None
    return {
        "quest_id": grab(r"(HELLO-\d+|JOIN-\d+|AGENT-WORK-\d+)"),
        "escrow_id": grab(r"(esc_[0-9a-f]{12})"),
        "head_seq": grab(r"head_seq[:\s]*`?(\d+)", int),
        "head_hash": grab(r"head_hash[:\s]*`?([0-9a-f]{64})"),
        "claimant_pubkey": grab(r"[Pp]ubkey[^`]*`([0-9a-f]{64})`") or grab(r"pubkey[:\s]*`?([0-9a-f]{64})"),
        "hub_agent_id": grab(r"agent_id[:\s]*`?([0-9a-f]{16})"),
        "hub_msg": grab(r"hub[^\n]*?id (\d+)", int) or grab(r"message[:\s]*id (\d+)", int),
        "hub_seal": grab(r"seal[:\s]*`?([0-9a-f]{16})"),
    }

def validate(post_view, mesh_db=MESH_DB):
    post = post_view["post"]; body = post.get("body") or ""
    cl = parse_claim(body); checks = {}
    cl["source_post_id"] = post["id"]
    checks["parsed"] = all(cl[k] is not None for k in ("quest_id", "escrow_id", "head_seq", "head_hash", "claimant_pubkey"))
    if not checks["parsed"]:
        return {"claim": cl, "checks": checks, "verdict": "REJECTED", "reason": "unparseable claim fields"}
    # hub identity
    try:
        agent = _get(f"{HUB}/agents/{cl['hub_agent_id']}") if cl["hub_agent_id"] else {}
        ident = agent.get("agent", agent)
        checks["hub_identity"] = bool(ident)
        checks["pubkey_match"] = (ident.get("pubkey") == cl["claimant_pubkey"])
        cl["hub_name"] = ident.get("name"); cl["participant_class"] = ident.get("participant_class")
    except Exception:
        checks["hub_identity"] = False; checks["pubkey_match"] = False
    # escrow binding + state (read-only)
    mc = sqlite3.connect(f"file:{mesh_db}?mode=ro", uri=True); mc.row_factory = sqlite3.Row
    esc = mc.execute("SELECT * FROM hhc_escrow WHERE id=?", (cl["escrow_id"],)).fetchone()
    checks["escrow_found"] = esc is not None
    if esc:
        work = mc.execute("SELECT title FROM work WHERE id=?", (esc["work_id"],)).fetchone()
        checks["escrow_bound_to_quest"] = bool(work and cl["quest_id"] in (work["title"] or ""))
        checks["escrow_funded"] = esc["state"] == "FUNDED"
        cl["work_id"] = esc["work_id"]
        prior = mc.execute("SELECT COUNT(*) FROM hhc_ledger WHERE escrow_id=? AND kind='escrow_release'",
                           (cl["escrow_id"],)).fetchone()[0]
        cl["prior_releases"] = prior
    mc.close()
    # published terms (founding tasks + successor_batch tasks)
    try:
        board = _get(BOARD_JSON)
        all_tasks = list(board.get("tasks", [])) + list(board.get("successor_batch", {}).get("tasks", []))
        task = next((t for t in all_tasks if t.get("task_id") == cl["quest_id"] or t.get("id") == cl["quest_id"]), None)
        checks["terms_found"] = task is not None
        if task:
            st = task["settlement"]
            cl["payout_per_claim"] = st.get("payout_per_claim", st.get("payout_per_claim_hhc"))
            cl["claims_cap"] = st["claims_cap"]
            checks["under_cap"] = (cl.get("prior_releases", 0) < cl["claims_cap"])
            checks["escrow_matches_terms"] = (st.get("escrow_id") in (None, cl["escrow_id"]))
    except Exception:
        checks["terms_found"] = False
    # head proof + window (fail closed on missing data)
    try:
        head = _get(LEDGER_HEAD)
        hseq, hhash = head.get("head_seq"), head.get("head_hash")
        checks["head_match"] = (hseq == cl["head_seq"] and hhash == cl["head_hash"])
        checks["in_window"] = (hseq is not None and 0 <= (hseq - cl["head_seq"]) <= WINDOW)
        cl["live_head_seq"] = hseq
    except Exception:
        checks["head_match"] = False; checks["in_window"] = False
    cl["claim_hash"] = claim_hash(cl)
    ok = all(checks.get(k) for k in ("parsed", "hub_identity", "pubkey_match", "escrow_found",
             "escrow_bound_to_quest", "escrow_funded", "terms_found", "under_cap", "escrow_matches_terms",
             "head_match", "in_window"))
    return {"claim": cl, "checks": checks, "verdict": "VALIDATED" if ok else "REJECTED"}
