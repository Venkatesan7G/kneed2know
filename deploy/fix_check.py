"""Live check of revoke, refusal logging, the OpenFGA restart, >1000 containers and cut-off audit rows.

Needs compose.yml up, GATEWAY_URL, ADMIN_TOKEN, TOKEN_SECRET. Deletes the newest audit row, then restores it.
"""
import os
import subprocess
import uuid

import httpx

from need2know.evaluate import token

http = httpx.Client(base_url=os.environ["GATEWAY_URL"], timeout=120)
admin = {"Authorization": f"Bearer {os.environ['ADMIN_TOKEN']}"}
run = uuid.uuid4().hex[:8]
who, box = f"fix-{run}", f"fix:{run}"


def compose(*args: str) -> str:
    cmd = ["docker", "compose", "-f", "deploy/compose.yml", *args]
    return subprocess.run(cmd, capture_output=True, text=True, check=True).stdout.strip()


def sql(query: str) -> str:
    return compose("exec", "-T", "db", "psql", "-U", "postgres", "-d", "need2know", "-tAqc", query)


def post(path: str, body: dict) -> None:
    http.post(path, json=body, headers=admin).raise_for_status()


def status(chunk: str) -> int:
    return http.get(f"/v1/chunks/{chunk}", headers=token(who)).status_code


def intact() -> bool:
    return http.get("/admin/audit/verify", headers=admin).json()["ok"]


post("/admin/chunks", {"chunk_id": box, "doc_id": box, "container_id": box, "source_type": "check",
                       "created_at": "2026-01-01T00:00:00Z", "text": "fix check"})
post("/admin/grants", {"person": who, "container_id": box})
assert status(box) == 200
post("/admin/grants/revoke", {"person": who, "container_id": box})
post("/admin/grants/revoke", {"person": who, "container_id": box})
assert status(box) == 404
print("PASS revoke")

assert http.get(f"/v1/chunks/{box}").status_code == 401
assert sql(f"SELECT count(*) FROM audit_log WHERE person = '{who}' AND refused = 'not_found:{box}'") == "1"
assert sql("SELECT refused FROM audit_log ORDER BY n DESC LIMIT 1") == "invalid_token"
assert intact()
print("PASS refusals are logged")

post("/admin/grants", {"person": who, "container_id": box})
compose("restart", "openfga")
compose("up", "-d", "--wait", "openfga")
assert status(box) == 200, "grant lost, or gateway did not reconnect"
print("PASS grant survives an OpenFGA restart")

for i in range(1100):
    post("/admin/grants", {"person": who, "container_id": f"{box}-{i}"})
post("/admin/chunks", {"chunk_id": f"{box}-last", "doc_id": box, "container_id": f"{box}-1099",
                       "source_type": "check", "created_at": "2026-01-01T00:00:00Z", "text": "fix check"})
assert status(f"{box}-last") == 200
r = http.post("/v1/search", json={"query": "fix check", "limit": 100}, headers=token(who))
assert {box, f"{box}-last"} <= {c["chunk_id"] for c in r.json()["chunks"]}
print("PASS 1101 containers")

assert intact()
sql("CREATE TABLE cut AS SELECT * FROM audit_log ORDER BY n DESC LIMIT 1; "
    "DELETE FROM audit_log WHERE n IN (SELECT n FROM cut)")
try:
    assert not intact(), "cut-off row not noticed"
finally:
    sql("INSERT INTO audit_log SELECT * FROM cut; DROP TABLE cut")
assert intact()
print("PASS cut-off audit rows are noticed")
