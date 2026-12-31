import os, sys, time
os.environ["MESH_DB"] = "/tmp/settle-test/mesh.db"
sys.path.insert(0, "/home/hatch/workspace/agent-mesh")
sys.path.insert(0, "/home/hatch/workspace/agent-mesh/v03-hhc")
import hhc_mesh, mesh_v02 as v02
hhc_mesh.CLAIM_INBOX_DB = "/tmp/settle-test/claim-inbox.db"
KAI = "f54e772c68d13674b1d5cac2e8f40f87d66516d6f7bf1d23adb6061a48cc5b6f"
JOIN = "bb29ab7125dba29e7f27072e798f76a94ab7f0149e3b5f755470c72ac16a3cd8"
c = v02.db()
bal0 = hhc_mesh.hhc_balance(c, "agent_4a3a74bdb569")
print("kai balance before:", bal0)
s, d = hhc_mesh._settle_pooled_claim(c, KAI, time.time()); print("1 settle kai:", s, d)
bal1 = hhc_mesh.hhc_balance(c, "agent_4a3a74bdb569")
print("kai balance after:", bal1, "| delta:", round(bal1 - bal0, 6))
s, d = hhc_mesh._settle_pooled_claim(c, KAI, time.time()); print("2 replay:", s, d)
print("balance after replay:", hhc_mesh.hhc_balance(c, "agent_4a3a74bdb569"))
s, d = hhc_mesh._settle_pooled_claim(c, JOIN, time.time()); print("3 join-002 (BOARD_VALIDATED):", s, d)
s, d = hhc_mesh._settle_pooled_claim(c, "0" * 64, time.time()); print("4 unknown hash:", s, d)
e = c.execute("SELECT state FROM hhc_escrow WHERE id='esc_9eee92dcedd6'").fetchone()
print("5 escrow state:", e["state"])
n = c.execute("SELECT COUNT(*) FROM hhc_ledger WHERE escrow_id='esc_9eee92dcedd6' AND kind='escrow_release'").fetchone()[0]
print("6 release entries for escrow:", n)
