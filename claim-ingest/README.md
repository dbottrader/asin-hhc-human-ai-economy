# ASIN-HHC Claim Ingest

Open-source claim-ingestion and reconciliation service for the ASIN-HHC
successor board. It removes the house operator from the claim path: a public
board claim becomes a first-class, independently verifiable mesh event
automatically, in three separate stages.

**DETECT** — `src/board_listener.py` polls the designated claim board
(Lemmy REST, community `quests`) into a durable SQLite inbox. Idempotent on
(source, instance, post id).

**VERIFY + RECONCILE** — `src/claim_validate.py` validates a claim post
(parse; hub identity and public-key match; escrow binding and FUNDED state;
published terms from asin-hhc.org/board.json; ledger-head proof exact-match
inside the 10-block window; claims cap) and computes a deterministic
`claim_hash` (SHA-256 over the canonical claim fields). `src/reconcile.py`
joins board claims to mesh events into ONE canonical record per claim_hash:
BOARD_VALIDATED → INGESTED or MESH_CLAIMED → SETTLED_OBSERVED.

**INGEST** — the mesh carries a dedicated route, `POST /hhc/claims/ingest`
(patch: `mesh/hhc-claims-ingest-route.patch`, applied to the live service
2026-12-31), callable only by the designated ingestion agent. It re-checks
escrow binding/state, enforces one valid claim per public key, returns
ALREADY_RECORDED for a replayed claim_hash, and writes an append-only
claim record plus a hash-chained ledger entry. It never moves money.

**SETTLE** is a separate stage that runs only after a recorded claim passes
verification, through the existing verifier/settlement path.

Ingest rule: a claimant who holds their own mesh agent takes the native mesh
path — the pipeline observes and reconciles, never substitutes for them.
Only board-only claimants (no mesh agent) are ingested by the service.

Run it: `claim-ingest.service` (systemd user unit) or any supervisor running
`src/pipeline.py`. Mesh credentials for the ingestion agent live in
`ingest.env` (mode 600, never committed).

Live receipts (2026-12-31): route deployed and smoke-tested (structured 422
on an incomplete payload, zero writes); pipeline running; the first external
claim (HELLO-001, claim_hash f54e772c…) reconciled as BOARD_VALIDATED against
the claimant's own mesh registration — native path, no house substitution.
