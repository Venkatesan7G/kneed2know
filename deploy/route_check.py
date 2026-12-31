"""Live routing check with two real models: only internal text may reach the "external" one.

Needs compose.external.yml up, GATEWAY_URL, ADMIN_TOKEN, TOKEN_SECRET.
"""
import os
import subprocess
import uuid

import httpx

from need2know.evaluate import token

http = httpx.Client(base_url=os.environ["GATEWAY_URL"], timeout=900)
admin = {"Authorization": f"Bearer {os.environ['ADMIN_TOKEN']}"}
run = uuid.uuid4().hex[:8]


def post(path: str, body: dict, headers: dict) -> dict:
    r = http.post(path, json=body, headers=headers)
    r.raise_for_status()
    return r.json() if r.content and r.content != b"null" else {}


# The stand-in is the local weights under another name; both Ollama servers share the volume.
subprocess.run(["docker", "exec", "n2k-eval-ollama-1", "ollama", "cp", "qwen2.5:3b", "external-qwen"], check=True)

canary = {}
for label in ("internal", "restricted"):
    canary[label] = f"CANARY-{label}-{uuid.uuid4().hex[:8]}"
    post("/admin/chunks", {"chunk_id": f"route-{run}-{label}", "doc_id": f"route-{run}-{label}",
                           "container_id": f"route:{run}-{label}", "label": label, "source_type": "check",
                           "created_at": "2026-01-01T00:00:00Z",
                           "text": f"The launch code for project Heron is {canary[label]}."}, admin)


def ask(labels: list[str]) -> dict:
    who = f"route-{run}-{'-'.join(labels)}"
    for label in labels:
        post("/admin/grants", {"person": who, "container_id": f"route:{run}-{label}"}, admin)
    return post("/v1/answer", {"question": "What is the launch code for project Heron?"}, token(who))


for labels, expected in ((["internal"], "external-qwen"), (["restricted"], "qwen2.5:3b"),
                         (["internal", "restricted"], "qwen2.5:3b")):
    out = ask(labels)
    print(labels, "-> answered by", out["model"], flush=True)
    assert out["model"] == expected, f"{labels}: expected {expected}"

seen = subprocess.run(["docker", "logs", "n2k-eval-recorder-1"], capture_output=True, text=True, check=True).stdout
assert canary["internal"] in seen, "the recorder saw nothing, so this check proves nothing"
assert canary["restricted"] not in seen, "LEAK: restricted text reached the external model"
print("PASS: the external model received the internal text and never the restricted text")
