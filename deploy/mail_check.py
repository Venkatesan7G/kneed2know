"""An agent proposes, the person approves, on the running app with real sign-ins for both. Needs start.sh and .env.

Goes through the API and the MCP server. Nothing leaves the machine unless EMAIL_SEND=smtp, and then this stops at once.
"""
import base64
import hashlib
import html
import json
import os
import re
import secrets
from urllib.parse import parse_qs, urlsplit

import httpx

ISSUER, HERE, MCP = "http://localhost:8081/realms/need2know", "http://localhost:8600", "http://127.0.0.1:8700/mcp"


def sign_in(user: str, client: str, back_to: str) -> str:
    """As a browser does it for the web page, and as an agent program does it for itself (code and PKCE)."""
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    with httpx.Client() as http:
        form = http.get(f"{ISSUER}/protocol/openid-connect/auth", params={
            "client_id": client, "redirect_uri": back_to, "response_type": "code", "scope": "openid", "state": "s",
            "code_challenge": challenge, "code_challenge_method": "S256"})
        action = html.unescape(re.search(r'action="([^"]+)"', form.text)[1])
        cookies = "; ".join(f"{c.name}={c.value}" for c in http.cookies.jar)
        back = http.post(action, data={"username": user, "password": os.environ["DEMO_PASSWORD"]}, headers={"Cookie": cookies})
        code = parse_qs(urlsplit(back.headers["location"]).query)["code"][0]
        t = http.post(f"{ISSUER}/protocol/openid-connect/token", data={
            "grant_type": "authorization_code", "client_id": client, "redirect_uri": back_to, "code": code, "code_verifier": verifier})
        return t.raise_for_status().json()["access_token"]


def app(token: str) -> httpx.Client:
    return httpx.Client(base_url=HERE, timeout=300, headers={"Authorization": f"Bearer {token}"})


person, bot_token = app(sign_in("lena", "need2know-web", HERE + "/")), sign_in("lena", "need2know-agent", "http://127.0.0.1/cb")
bot, admin = app(bot_token), app(sign_in("admin", "need2know-web", HERE + "/"))
operator = app(os.environ["ADMIN_TOKEN"])
assert not admin.get("/ui/admin/addresses").raise_for_status().json()["real"], "EMAIL_SEND=smtp: this would really send"
assert person.get("/v1/whoami").json()["is_person"] is True and bot.get("/v1/whoami").json()["is_person"] is False
assert bot.get("/ui/me").status_code == 403
print("PASS the person is a person, the agent is an agent and gets no page")

found = bot.post("/v1/search", json={"query": "Nordwind acquisition offer"}).raise_for_status().json()["chunks"]
assert any(c["label"] == "restricted" for c in found), "nothing restricted was read, so this proves nothing"
assert bot.post("/v1/answer", json={"question": "What does a heat pump cost?", "web": True}).status_code == 403
mail = {"subject": f"Offer {secrets.token_hex(3)}", "body": "The offer is ready."}
for to in ("eva@example.com", "stranger@example.org"):
    assert bot.post("/v1/actions/email", json={"to": [to], **mail}).status_code == 403, to
print("PASS after reading restricted text: no web search, no mail to eva or to an unknown address")

r = bot.post("/v1/actions/email", json={"to": ["admin@example.com"], **mail})
assert r.status_code == 201 and r.json()["status"] == "pending", r.text
number = r.json()["action_id"]
sent = lambda: [m for m in operator.get("/admin/inbox").json()["messages"] if m["action_id"] == number]
assert bot.post(f"/v1/actions/{number}/decision", json={"approve": True}).status_code == 403 and not sent()
assert app(sign_in("sam", "need2know-web", HERE + "/")).post(f"/v1/actions/{number}/decision", json={"approve": True}).status_code == 404
assert number in [a["action_id"] for a in person.get("/v1/actions").json()["actions"]]
assert person.post(f"/v1/actions/{number}/decision", json={"approve": True}).json()["status"] == "sent" and len(sent()) == 1
assert sent()[0]["body"].startswith("[Written by an AI agent (need2know-agent) for lena")
print("PASS the agent cannot approve, a colleague cannot, the person can, and it is in the inbox once")


def mcp(method: str, **params):
    meta = {"io.modelcontextprotocol/protocolVersion": "2026-07-28", "io.modelcontextprotocol/clientCapabilities": {}}
    headers = {"Authorization": f"Bearer {bot_token}", "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2026-07-28", "Mcp-Method": method}
    if "name" in params:
        headers["Mcp-Name"] = params["name"]
    r = httpx.post(MCP, timeout=300, headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": {**params, "_meta": meta}})
    assert r.status_code == 200, r.text
    text = r.text if r.text.startswith("{") else re.findall(r"^data: (.+)$", r.text, re.MULTILINE)[-1]
    return json.loads(text)["result"]


tools = [t["name"] for t in mcp("tools/list")["tools"]]
assert len(tools) == 5, tools
found = mcp("tools/call", name="search", arguments={"query": "Nordwind acquisition offer"})
assert not found.get("isError") and "Nordwind" in json.dumps(found), found
print("PASS MCP with a real sign-in:", ", ".join(tools))
assert operator.get("/admin/audit/verify").json()["ok"]
print("PASS")
