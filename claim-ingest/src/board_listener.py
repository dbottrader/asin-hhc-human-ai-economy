#!/usr/bin/env python3
"""ASIN-HHC claim-ingest stage 1 (DETECT): durable Lemmy claim-board inbox.

Polls the designated claim board (Lemmy REST, community "quests") and records
every newly observed post into a durable SQLite inbox. Detection only: this
stage never writes to the mesh and never pays anyone.
"""
import hashlib, json, os, sqlite3, time
import urllib.parse, urllib.request
from datetime import datetime, timezone

BASE = os.getenv("LEMMY_BASE_URL", "https://community.asin-hhc.org").rstrip("/")
COMMUNITY = os.getenv("LEMMY_COMMUNITY", "quests")
DB_PATH = os.getenv("CLAIM_INBOX_DB", os.path.join(os.path.dirname(__file__), "..", "claim-inbox.db"))
POLL_SECONDS = int(os.getenv("POLL_SECONDS", "30"))
PAGE_SIZE = 50

def init_db(path=None):
    with sqlite3.connect(path or DB_PATH) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS source_events(
            source TEXT NOT NULL, instance TEXT NOT NULL, source_id TEXT NOT NULL,
            source_uri TEXT, author_actor_id TEXT, published TEXT,
            payload_json TEXT NOT NULL, payload_sha256 TEXT NOT NULL,
            state TEXT NOT NULL DEFAULT 'DISCOVERED', first_seen TEXT NOT NULL,
            PRIMARY KEY (source, instance, source_id))""")
        db.execute("CREATE INDEX IF NOT EXISTS source_events_state ON source_events(state, first_seen)")

def get_posts(page, base=None, community=None):
    q = urllib.parse.urlencode({"community_name": community or COMMUNITY, "sort": "New", "page": page, "limit": PAGE_SIZE})
    req = urllib.request.Request(f"{base or BASE}/api/v3/post/list?{q}",
        headers={"Accept": "application/json", "User-Agent": "ASIN-HHC-Claim-Ingest/1.0"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())

def save_post(post_view, path=None):
    post = post_view["post"]; creator = post_view.get("creator", {})
    raw = json.dumps(post_view, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(raw.encode()).hexdigest()
    with sqlite3.connect(path or DB_PATH) as db:
        db.execute("""INSERT OR IGNORE INTO source_events(source,instance,source_id,source_uri,
            author_actor_id,published,payload_json,payload_sha256,first_seen)
            VALUES (?,?,?,?,?,?,?,?,?)""",
            ("lemmy", BASE, str(post["id"]), post.get("ap_id"), creator.get("actor_id"),
             post.get("published"), raw, digest, datetime.now(timezone.utc).isoformat()))
        return db.execute("SELECT changes()").fetchone()[0] == 1

def poll_once(path=None, base=None, community=None):
    inserted, page = 0, 1
    while True:
        posts = get_posts(page, base, community).get("posts", [])
        for item in posts:
            if save_post(item, path): inserted += 1
        if len(posts) < PAGE_SIZE: break
        page += 1
    return inserted

if __name__ == "__main__":
    init_db()
    while True:
        try:
            print(f"new source posts recorded: {poll_once()}", flush=True)
            time.sleep(POLL_SECONDS)
        except Exception as exc:
            print(f"poll failed; retrying: {exc}", flush=True)
            time.sleep(min(POLL_SECONDS * 2, 300))
