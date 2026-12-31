"""Sign in the way the browser does (code + PKCE), then ask as each role. Needs start.sh running."""
import atexit
import base64
import hashlib
import html
import os
import re
import secrets
import time
from urllib.parse import parse_qs, urlsplit

import httpx

ISSUER, HERE = "http://localhost:8081/realms/need2know", "http://localhost:8600/"


def sign_in(user: str, password: str | None = None) -> str:
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    with httpx.Client() as http:
        form = http.get(f"{ISSUER}/protocol/openid-connect/auth", params={
            "client_id": "need2know-web", "redirect_uri": HERE, "response_type": "code", "scope": "openid",
            "state": "s", "code_challenge": challenge, "code_challenge_method": "S256"})
        action = html.unescape(re.search(r'action="([^"]+)"', form.text)[1])
        # Keycloak marks its cookies Secure; browsers allow that on localhost, httpx does not, so pass them by hand
        cookies = "; ".join(f"{c.name}={c.value}" for c in http.cookies.jar)
        back = http.post(action, data={"username": user, "password": password or os.environ["DEMO_PASSWORD"]},
                         headers={"Cookie": cookies})
        code = parse_qs(urlsplit(back.headers["location"]).query)["code"][0]
        t = http.post(f"{ISSUER}/protocol/openid-connect/token", data={
            "grant_type": "authorization_code", "client_id": "need2know-web", "redirect_uri": HERE,
            "code": code, "code_verifier": verifier})
        return t.raise_for_status().json()["access_token"]


def switch(company: str) -> None:
    httpx.post(HERE + "ui/admin/demo/load", json={"name": company}, timeout=300,
               headers={"Authorization": f"Bearer {sign_in('admin')}"}).raise_for_status()


assert "app.js" in httpx.get(HERE).text
loaded = httpx.get(HERE + "ui/demo/sets", headers={"Authorization": f"Bearer {sign_in('admin')}"}).raise_for_status().json()["current"]
atexit.register(switch, loaded)  # leave the demo as it was, also after a failure
switch("trading")
for user, expected in (("eva", set()), ("sam", {"sales"}), ("lena", {"sales", "board"})):
    auth = {"Authorization": f"Bearer {sign_in(user)}"}
    me = httpx.get(HERE + "ui/me", headers=auth).raise_for_status().json()
    found = httpx.post(HERE + "v1/search", json={"query": "Nordwind acquisition holiday", "limit": 20},
                       headers=auth).raise_for_status().json()["chunks"]
    kinds = {c["doc_id"].split("-")[0] for c in found if c["container_id"].startswith("demo:")}
    assert kinds == expected | {"handbook"}, (user, kinds)
    out = httpx.post(HERE + "v1/answer", json={"question": "What is the Nordwind deal worth?"}, headers=auth,
                     timeout=600).raise_for_status().json()
    print(user, me["roles"], sorted(kinds), "->", out["answer"][:100].replace("\n", " "))

def as_user(user, password=None):
    return httpx.Client(base_url=HERE, timeout=600, headers={"Authorization": f"Bearer {sign_in(user, password)}"})


def ok(response):
    return response.raise_for_status().json()


def docs_of(client):
    return {c["doc_id"] for c in ok(client.post("/v1/search", json={"query": "zebra launch", "limit": 50}))["chunks"]}


admin, eva = as_user("admin"), as_user("eva")
assert eva.get("/ui/admin/users").status_code == 403
run = secrets.token_hex(3)
name, password, source = f"t{run}", "pass-" + run + "-long", f"t-{run}"
ok(admin.post("/ui/admin/users", json={"username": name, "password": password, "roles": []}))
ok(admin.post("/ui/admin/sources", json={"name": source, "audience": "privileged"}))
ok(admin.post(f"/ui/admin/sources/{source}/documents", params={"filename": "plan.txt"},
              content=b"The zebra launch date is 5 May.", headers={"Content-Type": "application/octet-stream"}))
new = as_user(name, password)
assert "plan.txt" not in docs_of(new), "an ordinary user read a privileged source"
assert "plan.txt" in docs_of(admin)
print("PASS admin: user, source, document")
assert ok(admin.post(f"/ui/admin/users/{name}/bump", json={"role": "privileged", "minutes": 1}))["sources"]
assert "plan.txt" in docs_of(new)
time.sleep(65)
assert "plan.txt" not in docs_of(new), "temporary access did not end"
print("PASS temporary access ends by itself")
ok(admin.put(f"/ui/admin/users/{name}/sources", json={"sources": [source]}))
assert "plan.txt" in docs_of(new), "a source given by name is not readable"
ok(admin.put(f"/ui/admin/users/{name}/sources", json={"sources": []}))
assert "plan.txt" not in docs_of(new)
print("PASS a source given to one person, and taken back")
ok(admin.put(f"/ui/admin/users/{name}/roles", json={"roles": ["privileged"]}))
assert "plan.txt" in docs_of(new)
ok(admin.delete(f"/ui/admin/users/{name}"))
assert "plan.txt" not in docs_of(new), "a deleted user can still read"
ok(admin.delete(f"/ui/admin/sources/{source}"))
assert "plan.txt" not in docs_of(admin)
print("PASS role change, delete user, delete source")

question = {"question": "Which company do we plan to acquire?"}
sam = as_user("sam")
assert eva.post("/ui/demo/ask", json={"persona": "privileged", **question}).status_code == 403
assert as_user("sara").get("/ui/demo/data").status_code == 403
assert not any(d.startswith("board") for d in docs_of(sam)), "the demo role gave sam privileged reading rights"
assert [a["name"] for a in ok(eva.get("/ui/access"))] == ["demo-everyone"]
lena = as_user("lena")
for path in ("traces", "metrics", "metrics/history", "api"):
    assert eva.get(f"/ui/{path}").status_code == sam.get(f"/ui/{path}").status_code == 403, path
    assert lena.get(f"/ui/{path}").status_code == 200, path
assert lena.get("/ui/admin/audit").status_code == 403 and ok(admin.get("/ui/admin/audit"))["intact"]
assert ok(admin.post("/ui/admin/demo/load", json={"name": "solar"}))["documents"] == 10
assert "board-leipzig" in {d["doc_id"] for d in ok(sam.get("/ui/demo/data?persona=privileged"))}
for view in ("", "?persona=staff"):  # an ordinary employee is not even sent the names of locked documents
    assert {d["audience"] for d in ok(sam.get("/ui/demo/data" + view))} == {"everyone"}
    assert {q["audience"] for q in ok(sam.get("/ui/demo/sets" + view))["questions"]} == {"everyone"}
assert ok(admin.post("/ui/admin/demo/load", json={"name": "trading"}))["documents"] == 6
assert "board-leipzig" not in {d["doc_id"] for d in ok(sam.get("/ui/demo/data?persona=privileged"))}
print("PASS demo only for admins and the demo role; metrics, traces and API only for admins and privileged")
for persona in ("staff", "privileged"):
    tid = f"{run}-{persona}"
    out = ok(sam.post("/ui/demo/ask", json={"persona": persona, **question}, headers={"X-Trace-Id": tid}))
    steps = [s["step"] for s in ok(sam.get(f"/ui/trace/{tid}"))["steps"]]
    assert "blocked" not in out
    print(persona, "->", out["answer"][:100].replace("\n", " "), "|", ",".join(steps))
    assert ("Fjord" in out["answer"]) == (persona == "privileged")
assert len(ok(admin.get("/ui/traces"))) > 0
print("metrics", ok(admin.get("/ui/metrics")))
print("api paths", [e["path"] for e in ok(admin.get("/ui/api"))])
assert ok(httpx.get(HERE + "admin/audit/verify", headers={"Authorization": f"Bearer {os.environ['ADMIN_TOKEN']}"}))["ok"]
for f in ("app.js", "pages.js", "insight.js", "style.css"):
    assert httpx.get(f"{HERE}ui/static/{f}").status_code == 200
print("PASS")
