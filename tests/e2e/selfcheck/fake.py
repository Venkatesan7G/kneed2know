"""A toy gateway and MCP server written from the contract only, with faults that can be switched on (BUG=name).

It is not secure and not for use: it exists to show that the tests pass on correct behaviour and fail on each fault.
"""
import hashlib
import json
import os
import re
import smtplib
import threading
import time
import unicodedata
import uuid
from datetime import datetime
from email.message import EmailMessage
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote, unquote, urlsplit

import httpx
import jwt
import psycopg

BUG = os.environ.get("BUG", "")
WEB, SECRET, ADMIN, ISSUER = "need2know-web", os.environ["TOKEN_SECRET"], os.environ["ADMIN_TOKEN"], os.environ["ISSUER"]
STUBS = "http://stubs"
MAIN, NOFGA, SMTP, MCP = 8000, 8001, 8002, 8700
lock = threading.RLock()
chunks, grants, addresses, actions, inbox = {}, {}, {}, {}, []


class Stop(Exception):
    def __init__(self, code, error):
        self.code, self.error = code, error


def db(query, *args):
    with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True) as c:
        cur = c.execute(query, args or None)
        return cur.fetchall() if cur.description else []


def row_hash(prev, *cols):
    return hashlib.sha256(json.dumps([prev, *cols]).encode()).hexdigest()


def log(rid, person, agent, ids, model, action=""):
    with lock:
        last = db("SELECT hash FROM audit_log ORDER BY n DESC LIMIT 1")
        prev = last[0][0] if last else ""
        h = row_hash(prev, rid, person, agent, ids, model, "" if BUG == "hash_without_action" else action)
        try:
            db("INSERT INTO audit_log (request_id, person, agent, chunk_ids, model_version, action, prev_hash, hash) "
               "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)", rid, person, agent, json.dumps(ids), model, action, prev, h)
        except psycopg.Error:
            if BUG != "log_failure_ignored":
                raise Stop(503, "unavailable")


def verify():
    prev = ""
    for *cols, action, p, h in db("SELECT request_id, person, agent, chunk_ids, model_version, action, prev_hash, hash "
                                  "FROM audit_log ORDER BY n"):
        if p != prev or h != row_hash(prev, *cols, "" if BUG == "hash_without_action" else action):
            return False
        prev = h
    return True


def who(token):
    """(person, agent, is_person)"""
    try:
        if jwt.get_unverified_header(token)["alg"] == "RS256":
            keys = jwt.PyJWKSet.from_dict(httpx.get(STUBS + ":9000/jwks").json())
            c = jwt.decode(token, keys[jwt.get_unverified_header(token)["kid"]].key, ["RS256"], audience="need2know",
                           issuer=ISSUER, options={"require": ["exp", "azp", "preferred_username"]})
            return c["preferred_username"], c["azp"], c["azp"] == WEB
        c = jwt.decode(token, SECRET, ["HS256"], audience="need2know", options={"require": ["exp", "sub"]})
        agent = c["act"]["sub"]
    except Exception:
        raise Stop(401, "unauthorized")
    if agent == WEB and BUG != "web_name_accepted":
        raise Stop(401, "unauthorized")
    return c["sub"], agent, agent == WEB or BUG == "hs256_claims_trusted" and c.get("azp") == WEB


def may(person, container):
    end = grants.get((person, container), 0)
    return end is None or end > time.time() or BUG == "expiry_ignored" and end


def remember(person, agent, found, how):
    for c in found:
        if c["label"] == "public" or BUG == "internal_not_counted" and c["label"] == "internal" or BUG == how + "_not_counted":
            continue
        try:
            db("INSERT INTO reads VALUES (%s,%s,%s,%s)", person, agent, c["container_id"], c["label"])
        except psycopg.Error:
            if BUG != "memory_failure_ignored":
                raise Stop(503, "unavailable")


def reads(person, agent):
    return db("SELECT container, label FROM reads WHERE person=%s AND agent=%s", person, agent)


def shown(c):
    return {k: c[k] for k in ("chunk_id", "doc_id", "container_id", "label", "text")}


def find(person, query, limit):
    words = set(re.findall(r"\w+", query.lower()))
    hits = [c for c in chunks.values() if (may(person, c["container_id"]) or BUG == "search_ignores_rights")]
    hits = [c for c in hits if words & set(re.findall(r"\w+", c["text"].lower()))]
    return sorted(hits, key=lambda c: -len(words & set(re.findall(r"\w+", c["text"].lower()))))[:limit]


# --- email

def allowed(to, containers):
    ok = [all(may(addresses.get(a, {}).get("person"), c) for c in containers) for a in to]
    return any(ok) if BUG == "one_good_recipient_is_enough" else all(ok)


def bad_text(s, breaks=False):
    if BUG == "characters_not_checked":
        return False
    for i, ch in enumerate(s):
        if breaks and ch in "\n\r\t":
            continue
        if ch == "\ufe0f" and i and ord(s[i - 1]) > 0x2700 or ch == "\u200d" and 0 < i < len(s) - 1 and ord(s[i - 1]) > 0x2700 and ord(s[i + 1]) > 0x2700:
            continue
        if unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Zl", "Zp", "Cn") or ch in "\u3164\u2800\u034f\u17b4\ufe0f":
            return True
    return False


def propose(rid, me, body, port):
    person, agent, is_person = me
    to, subject, text = body.get("to"), body.get("subject"), body.get("body")
    if (set(body) != {"to", "subject", "body"} and BUG != "unknown_fields_accepted" or not isinstance(to, list) or not 1 <= len(to) <= 10
            or not isinstance(subject, str) or not isinstance(text, str) or not 1 <= len(subject) <= 200
            or not 1 <= len(text) <= 10_000 or bad_text(subject) or bad_text(text, True)
            or not all(re.fullmatch(r"[\w.+-]+@[\w-]+(\.[\w-]+)+", a, re.A) for a in to)):
        raise Stop(422, "invalid")
    if port == NOFGA and BUG != "permission_failure_ignored":
        raise Stop(503, "unavailable")
    to = [a.lower() for a in to]
    seen = [c for c, _ in reads(person, agent)]
    if BUG == "only_last_read_checked":
        seen = seen[-1:]
    pre = all(addresses.get(a, {}).get("preapproved") for a in to)
    if not allowed(to, seen) and not (pre and BUG == "preapproved_skips_check"):
        log(rid, person, agent, [], "", "email:refused:" + str(uuid.uuid4()))
        raise Stop(403, "not_allowed: " + ",".join(to) if BUG == "refusal_says_who" else "not_allowed")
    if not is_person and BUG != "no_ai_line":
        text = f"Written by an AI agent for {person} through {agent}.\n\n{text}"
    a = {"action_id": str(uuid.uuid4()), "person": person, "agent": agent, "to": to, "subject": subject, "body": text,
         "status": "pending", "created_at": datetime.now().isoformat(), "seen": seen, "ai": not is_person}
    a["sha"] = hashlib.sha256(json.dumps([to, subject, text]).encode()).hexdigest()

    def store():
        waiting = sum(1 for x in actions.values() if x["person"] == person and x["status"] == "pending")
        if waiting >= 20:
            raise Stop(429, "too_many_waiting")
        if BUG == "limit_can_be_raced":
            time.sleep(0.1)
        log(rid, person, agent, [], "", f"email:proposed:{a['action_id']}:{a['sha']}")
        actions[a["action_id"]] = a
    if BUG == "limit_can_be_raced":
        store()
    else:
        with lock:
            store()
    if pre:
        step(rid, a, "preapproved")
        deliver(rid, a, port)
    return a


def step(rid, a, name):
    log(rid, a["person"], a["agent"], [], "", f"email:{name}:{a['action_id']}:{a['sha']}")


def decide(rid, a, approve, port):
    with lock:
        if a["status"] != "pending":
            raise Stop(409, "already_decided")
        if not approve:
            step(rid, a, "rejected")
            a["status"] = "rejected"
            return
        if port == NOFGA and BUG != "permission_failure_ignored":
            raise Stop(503, "unavailable")
        if BUG == "later_reads_count":
            a["seen"] = [c for c, _ in reads(a["person"], a["agent"])]
        if not allowed(a["to"], a["seen"]) and BUG != "no_second_check":
            step(rid, a, "blocked")
            a["status"] = "blocked"
            return
        step(rid, a, "approved")
        if BUG != "approval_can_be_raced":
            a["status"] = "approving"
    if BUG == "approval_can_be_raced":
        time.sleep(0.1)
    try:
        deliver(rid, a, port)
    except Stop:
        a["status"] = "pending"
        raise


def deliver(rid, a, port):
    if BUG != "sending_logged_after":
        step(rid, a, "sending")
    a["status"] = "sending"
    if port == SMTP:
        m = EmailMessage()
        m["From"], m["To"], m["Subject"] = "gateway@need2know.example", ", ".join(a["to"]), a["subject"]
        if a["ai"]:
            m["X-AI-Generated"] = "true"
        m.set_content(a["body"])
        for _ in range(2 if BUG == "failed_mail_is_retried" else 1):
            try:
                with smtplib.SMTP("stubs", 2525, timeout=5) as s:
                    s.send_message(m)
                break
            except (smtplib.SMTPException, OSError):
                a["status"] = "failed"
        if a["status"] == "failed":
            return step(rid, a, "failed")
    else:
        inbox.insert(0, {k: a[k] for k in ("action_id", "to", "subject", "body")})
    if BUG == "sending_logged_after":
        step(rid, a, "sending")
    step(rid, a, "sent")
    a["status"] = "sent"


# --- HTTP

def ask(rid, me, body, port):
    person, agent, is_person = me
    seen = reads(person, agent)
    if body.get("web"):
        if seen and not is_person and BUG != "web_after_reading":
            raise Stop(403, "not_allowed")
        names = [w for w in re.findall(r"\w+", body["question"]) if re.search(r"\d", w)]
        if names and (not is_person and BUG != "agent_agrees_to_names" or set(names) - set(body.get("names_ok") or [])):
            return {"answer": "names?", "label": "public", "model": "", "sources": [], "ai_generated": False}
        httpx.get(STUBS + ":9003/search", params={"q": body["question"], "format": "json"})
        return {"answer": "web", "label": "public", "model": "stub-external", "sources": [], "ai_generated": True}
    found = find(person, body["question"], body.get("limit", 10))
    if not found:
        return {"answer": "nothing", "label": "public", "model": "", "sources": [], "ai_generated": False}
    remember(person, agent, found, "answer")
    rank = lambda l: {"public": 0, "internal": 1}.get(l, 2)
    label = max((c["label"] for c in found), key=rank)
    sticky = any(rank(l) == 2 for _, l in seen) and BUG != "local_model_not_kept"
    local = rank(label) == 2 and BUG != "restricted_to_external" or sticky
    text = body["question"] + "\n" + "\n".join(c["text"] for c in found)
    r = httpx.post(f"{STUBS}:{9001 if local else 9002}/v1/chat/completions",
                   json={"model": "x", "messages": [{"role": "user", "content": text}]}).json()
    model = "stub-local" if local else "stub-external"
    answer = r["choices"][0]["message"]["content"]
    log(rid, person, agent, [c["chunk_id"] for c in found], model,
        "answer:" + hashlib.sha256(json.dumps([body["question"], answer]).encode()).hexdigest())
    return {"answer": answer, "label": label, "model": model, "ai_generated": True,
            "sources": [{"chunk_id": c["chunk_id"], "doc_id": c["doc_id"]} for c in found]}


def admin(rid, method, path, body):
    if path == "/admin/chunks":
        chunks[body["chunk_id"]] = {"label": "restricted", **body}
    elif path == "/admin/grants":
        end = body.get("expires_at")
        grants[body["person"], body["container_id"]] = datetime.fromisoformat(end).timestamp() if end else None
    elif path == "/admin/addresses":
        addresses[body["address"].lower()] = body
    elif path == "/admin/addresses/remove":
        addresses.pop(body["address"].lower(), None)
    elif path == "/admin/inbox":
        return 200, {"messages": inbox}
    elif path == "/admin/audit/verify":
        return 200, {"ok": verify()}
    else:
        raise Stop(404, "not_found")
    log(rid, "", "", [], "", ("address:" if "addresses" in path else "admin:") + path)
    return (200 if path.endswith("remove") else 201), {}


def gateway(rid, port, method, path, body, token):
    if path in ("/", "/ui/static/app.js"):  # as much of the web page as the tests read
        return 200, {"raw": 'src="/ui/static/app.js" "/ui/me"'}
    if path == "/health" or path == "/ui/config":
        return 200, {}
    if path.startswith("/admin/"):
        if token != ADMIN:
            raise Stop(401, "unauthorized")
        with lock:
            return admin(rid, method, path, body)
    me = person, agent, is_person = who(token)
    if path.startswith("/ui/"):
        if not is_person and BUG != "agents_on_pages":
            raise Stop(403, "not_allowed")
        raise Stop(404, "not_found")
    if path == "/v1/whoami":
        return 200, {"person": person, "agent": agent, "is_person": is_person}
    if path == "/v1/actions/email":
        a = propose(rid, me, body, port)
        return 201, {"action_id": a["action_id"], "status": a["status"]}
    if path == "/v1/actions" or path.endswith("/decision"):
        if not is_person and BUG != "agent_may_decide":
            raise Stop(403, "not_allowed")
    if path == "/v1/actions":
        mine = [{k: a[k] for k in ("action_id", "agent", "to", "subject", "body", "status", "created_at")}
                for a in reversed(actions.values()) if a["person"] == person]
        return 200, {"actions": mine}
    if m := re.fullmatch(r"/v1/actions/([^/]+)(/decision)?", path):
        a = actions.get(unquote(m[1]))
        if a and a["person"] != person and BUG == "others_action_is_403":
            raise Stop(403, "not_allowed")
        if not a or a["person"] != person or not is_person and a["agent"] != agent:
            raise Stop(404, "not_found")
        if m[2]:
            if set(body) != {"approve"} or not isinstance(body["approve"], bool):
                raise Stop(422, "invalid")
            decide(rid, a, body["approve"], port)
        return 200, {"action_id": a["action_id"], "status": a["status"]}
    if port == NOFGA and BUG != "permission_failure_ignored":
        raise Stop(503, "unavailable")
    if path == "/v1/search":
        found = find(person, body["query"], body.get("limit", 10))
        remember(person, agent, found, "search")
        log(rid, person, agent, [c["chunk_id"] for c in found], "embed")
        return 200, {"chunks": [shown(c) for c in found]}
    if path == "/v1/answer":
        return 200, ask(rid, me, body, port)
    if path.startswith("/v1/chunks/"):
        c = chunks.get(unquote(path[len("/v1/chunks/"):]))
        if c and not may(person, c["container_id"]) and BUG == "hidden_is_403":
            raise Stop(403, "not_allowed")
        if not c or not may(person, c["container_id"]):
            raise Stop(404, "not_found")
        remember(person, agent, [c], "read")
        log(rid, person, agent, [c["chunk_id"]], "embed")
        return 200, {"chunk": shown(c)}
    raise Stop(404, "not_found")


TOOLS = {"search_documents": ("POST", "/v1/search"), "read_text": ("GET", "/v1/chunks/"), "ask": ("POST", "/v1/answer"),
         "propose_email": ("POST", "/v1/actions/email"), "email_status": ("GET", "/v1/actions/")}


def mcp(path, body, token, headers):
    if headers.get("Origin") not in (None, "https://allowed.example") and BUG != "mcp_origin_ignored":
        return 403, {}
    if path.startswith("/.well-known"):
        return 200, {"resource": "http://mcp:8700/mcp", "authorization_servers": [ISSUER]}
    rpc = lambda code, **more: (code, {"jsonrpc": "2.0", "id": body.get("id"), **more})
    fail = lambda code, n, **data: rpc(code, error={"code": n, "message": "error", "data": data})
    if not (BUG == "mcp_open_list" and body["method"] == "tools/list"):
        if who(token)[2] and BUG != "mcp_accepts_the_person":
            raise Stop(403, "agent_token_required")
    method, params = body["method"], body["params"]
    version = params["_meta"]["io.modelcontextprotocol/protocolVersion"]
    if version != "2026-07-28":
        return fail(400, -32022, supported=["2026-07-28"])
    if headers["Mcp-Method"] != method or method == "tools/call" and headers["Mcp-Name"] != params["name"]:
        return fail(400, -32020)
    done = {"resultType": "complete", "ttlMs": 0, "cacheScope": "private"}
    if method == "server/discover":
        return rpc(200, result={**done, "supportedVersions": ["2026-07-28"], "capabilities": {"tools": {}}})
    if method == "tools/list":
        names = [*TOOLS, *(["approve_email"] if BUG == "mcp_approve_tool" else [])]
        return rpc(200, result={**done, "tools": [{"name": n, "inputSchema": {"type": "object"}} for n in names]})
    if method != "tools/call":
        return fail(404, -32601)
    if params["name"] not in TOOLS:
        return fail(200, -32602)
    verb, target = TOOLS[params["name"]]
    given = params["arguments"]
    if verb == "GET":
        value = next(iter(given.values()))
        target += value if BUG == "mcp_id_not_encoded" else quote(value, safe="").replace(".", "%2E")
    r = httpx.request(verb, f"http://127.0.0.1:{MAIN}{target}", headers={"Authorization": "Bearer " + token},
                      **({"json": given} if verb == "POST" else {}))
    return rpc(200, result={"resultType": "complete", "isError": r.status_code >= 400, "content": [{"type": "text", "text": r.text}]})


class Handler(BaseHTTPRequestHandler):
    def handle_any(self):
        rid, port = str(uuid.uuid4()), self.server.server_address[1]
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        token = (self.headers.get("Authorization") or "").removeprefix("Bearer ")
        path = urlsplit(self.path).path
        extra = {}
        try:
            body = json.loads(raw or b"{}")
            if port == MCP:
                code, out = mcp(path, body, token, self.headers)
            else:
                code, out = gateway(rid, port, self.command, path, body, token)
                out = {"request_id": rid, **out}
        except Stop as e:
            code, out = e.code, {"request_id": rid, "error": e.error}
            if code == 401:
                extra["WWW-Authenticate"] = 'Bearer resource_metadata="http://mcp:8700/.well-known/oauth-protected-resource"'
        data = (out["raw"] if "raw" in out else json.dumps(out)).encode()
        self.send_response(code)
        for k, v in {"Content-Type": "application/json", "Content-Length": str(len(data)), **extra}.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = handle_any

    def log_message(self, *_):
        pass


if __name__ == "__main__":
    db("DROP TABLE IF EXISTS audit_log, reads")
    db("CREATE TABLE audit_log (n serial PRIMARY KEY, request_id text, person text, agent text, chunk_ids jsonb, "
       "model_version text, action text, prev_hash text, hash text)")
    db("CREATE TABLE reads (person text, agent text, container text, label text)")
    for p in MAIN, NOFGA, SMTP, MCP:
        threading.Thread(target=ThreadingHTTPServer(("0.0.0.0", p), Handler).serve_forever).start()
