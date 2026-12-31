"""Live check: one question answered from an internal note plus the public web.

Needs compose.yml + compose.web.yml up, GATEWAY_URL, ADMIN_TOKEN, TOKEN_SECRET. Sends the question to the web.
"""
import os
import uuid

import httpx

from need2know.evaluate import token

http = httpx.Client(base_url=os.environ["GATEWAY_URL"], timeout=900)
admin = {"Authorization": f"Bearer {os.environ['ADMIN_TOKEN']}"}
run = uuid.uuid4().hex[:8]
box = f"web:{run}"

http.post("/admin/chunks", headers=admin, json={
    "chunk_id": box, "doc_id": box, "container_id": box, "label": "internal", "source_type": "check",
    "created_at": "2026-01-01T00:00:00Z", "text": "Our billing service runs on PostgreSQL 14."}).raise_for_status()
http.post("/admin/grants", headers=admin, json={"person": box, "container_id": box}).raise_for_status()
r = http.post("/v1/answer", headers=token(box), json={
    "question": "Which PostgreSQL version does our billing service run, and when does PostgreSQL 14 reach end of life?",
    "web": True, "names_ok": ["PostgreSQL"]})
r.raise_for_status()
out = r.json()
print(out["model"], out["label"])
print(out["answer"])
for s in out["web_sources"]:
    print(" ", s["url"])
assert out["web_sources"] and out["sources"], "expected both an internal and a web source"
print("PASS")
