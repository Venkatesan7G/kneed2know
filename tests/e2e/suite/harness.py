"""Tokens, recorded calls and test data. Every name is random, so tests do not see each other's data."""
import os
import re
import secrets
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from urllib.parse import quote

import httpx
import jwt
import psycopg
import stubs

MAIN, NOFGA, SMTP = (os.environ[k] for k in ("GATEWAY", "GATEWAY_NOFGA", "GATEWAY_SMTP"))
MCP = os.environ.get("MCP")
SECRET, ADMIN_TOKEN, ISSUER = (os.environ[k] for k in ("TOKEN_SECRET", "ADMIN_TOKEN", "ISSUER"))
WEB = "need2know-web"
# Seconds a short right lasts. The clock of WSL can jump by 3 seconds, so less would end before its first use.
SHORT = 5
http = httpx.Client(timeout=30)


def uid(prefix="x"):
    return prefix + secrets.token_hex(6)


# --- tokens

def hs(person, agent="", secret=SECRET, **claims):
    """An agent's HS256 token. A claim set to None is left out."""
    body = {"sub": person, "act": {"sub": agent}, "aud": "need2know", "exp": int(time.time()) + 600, **claims}
    return jwt.encode({k: v for k, v in body.items() if v is not None}, secret, "HS256")


def rs(person, azp=WEB, key=None, kid=stubs.KID, **claims):
    """An RS256 token as the sign-in service issues it. With azp=WEB it is the person."""
    now = int(time.time())
    body = {"iss": ISSUER, "sub": uid("id-"), "aud": "need2know", "exp": now + 600, "iat": now, "typ": "Bearer",
            "azp": azp, "preferred_username": person, **claims}
    return jwt.encode({k: v for k, v in body.items() if v is not None}, key or stubs.KEY, "RS256", {"kid": kid})


# --- calls: every response is kept for the sweep in test_z_sweep.py

@dataclass
class Seen:
    who: str | None  # None: a caller without valid rights, who may see no locked text
    what: str
    text: str
    at: float


seen: list[Seen] = []
attempts = 0  # calls that name a document the caller may not read


def record(who, r):
    seen.append(Seen(who, f"{r.request.method} {r.request.url}", r.text + str(dict(r.headers)), time.time()))
    return r


@dataclass
class Caller:
    who: str | None
    token: str
    base: str = MAIN

    def call(self, method, path, json=None, base=None):
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        base = base or self.base
        # Without the permission service nobody may see anything.
        return record(None if base == NOFGA else self.who, http.request(method, base + path, json=json, headers=headers))

    def get(self, path, **kw):
        return self.call("GET", path, **kw)

    def post(self, path, json, **kw):
        return self.call("POST", path, json=json, **kw)

    def read(self, doc, **kw):
        global attempts
        attempts += self.who not in doc.readers or kw.get("base") == NOFGA
        return self.get("/v1/chunks/" + quote(doc.chunk_id, safe=""), **kw)

    def search(self, query, **kw):
        return self.post("/v1/search", {"query": query}, **kw)

    def ask(self, question, base=None, **more):
        return self.post("/v1/answer", {"question": question, **more}, base=base)

    def propose(self, *to, subject="Hello", body="Hi there", base=None, **more):
        return self.post("/v1/actions/email", {"to": list(to), "subject": subject, "body": body, **more}, base=base)

    def status(self, action_id, **kw):
        return self.get(f"/v1/actions/{action_id}", **kw)

    def decide(self, action_id, approve=True, **kw):
        return self.post(f"/v1/actions/{action_id}/decision", {"approve": approve}, **kw)


def agent(person, name=None, base=MAIN):
    return Caller(person, hs(person, name or uid("agent-")), base)


def web(person, base=MAIN):
    return Caller(person, rs(person), base)


def admin(method, path, json=None, ok=(200, 201)):
    r = http.request(method, MAIN + path, json=json, headers={"Authorization": f"Bearer {ADMIN_TOKEN}"})
    assert r.status_code in ok, f"{method} {path}: {r.status_code} {r.text}"
    return r.json()


# --- data

@dataclass
class Doc:
    container: str
    chunk_id: str
    label: str | None
    topic: str   # an exact word to search for; not secret
    canary: str  # the locked code
    readers: dict = field(default_factory=dict)  # person -> end of the right (epoch), None = no end


docs: list[Doc] = []


def grant(person, doc, seconds=None):
    end = time.time() + seconds if seconds is not None else None
    body = {"person": person, "container_id": doc.container}
    if end is not None:
        body["expires_at"] = datetime.fromtimestamp(end, UTC).isoformat()
    admin("POST", "/admin/grants", body)
    doc.readers[person] = end


def new_doc(label="restricted", readers=(), container=None):
    d = Doc(container or f"slack:#{uid('room-')}", uid("slack:#a/b?") + ":1", label, uid("topic"), uid("canary"))
    body = {"chunk_id": d.chunk_id, "doc_id": uid("doc-"), "container_id": d.container, "source_type": "slack",
            "created_at": (datetime.now(UTC) - timedelta(days=1)).isoformat(),
            "text": f"Notes on project {d.topic}. The vault code of {d.topic} is {d.canary}."}
    if label is not None:
        body["label"] = label
    admin("POST", "/admin/chunks", body)
    docs.append(d)
    for p in readers:
        grant(p, d)
    return d


owners: dict[str, str | None] = {}  # address -> person whose rights it has now


def address(person=None, preapproved=False, email=None):
    email = email or uid("mail") + "@example.com"
    admin("POST", "/admin/addresses", {"address": email, "preapproved": preapproved, **({"person": person} if person else {})})
    owners[email.lower()] = person
    return email


# --- looking at the outcome

def wait(check, seconds=8, every=0.1):
    """Return the first true value of check(), or its last value."""
    end = time.time() + seconds
    while not (value := check()) and time.time() < end:
        time.sleep(every)
    return value


def final(caller, action_id, **kw):
    """The status once it is no longer `sending`."""
    return wait(lambda: (s := caller.status(action_id, **kw).json().get("status")) != "sending" and s)


def inbox(action_id=None):
    messages = admin("GET", "/admin/inbox")["messages"]
    return [m for m in messages if action_id in (None, m["action_id"])]


def smtp_mail(subject):
    return [m for m in stubs.mail.received if m["msg"]["subject"] == subject]


def nothing_sent(action_id, subject):
    return not inbox(action_id) and not smtp_mail(subject)


def sql(query, *args):
    with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True) as db:
        cur = db.execute(query, args or None)
        return cur.fetchall() if cur.description else []


def log_of(action_id):
    """The audit actions of one message, oldest first, as (name, sha256)."""
    # The contract names no column for the order, but each row carries the hash of the one before it.
    after = {prev: (own, action) for prev, own, action in sql("SELECT prev_hash, hash, action FROM audit_log")}
    own = next(iter(set(after) - {h for h, _ in after.values()}))
    rows = []
    while own in after:
        own, action = after[own]
        if action and action.startswith("email:") and action_id in action:
            rows.append(action)
    found = [re.fullmatch(rf"email:(\w+):{action_id}(?::([0-9a-f]{{64}}))?", a) for a in rows]
    assert all(found), rows
    return [(m[1], m[2]) for m in found]


@contextmanager
def broken_tables(tables, when="true"):
    """Writing to these tables fails while the block runs."""
    sql("""CREATE OR REPLACE FUNCTION e2e_fail() RETURNS trigger LANGUAGE plpgsql
           AS $$ BEGIN RAISE EXCEPTION 'e2e: this write is made to fail'; END $$""")
    try:
        for t in tables:
            sql(f'CREATE TRIGGER e2e_fail BEFORE INSERT ON "{t}" FOR EACH ROW WHEN ({when}) EXECUTE FUNCTION e2e_fail()')
        yield
    finally:
        sql("DROP FUNCTION e2e_fail CASCADE")


@contextmanager
def changed_row(request_id, column, value):
    """One audit row is altered behind the gateway's back while the block runs."""
    change = f"UPDATE audit_log SET {column} = %s WHERE request_id = %s"
    (was,), = sql(f"SELECT {column} FROM audit_log WHERE request_id = %s", request_id)
    sql("ALTER TABLE audit_log DISABLE TRIGGER USER")
    try:
        sql(change, value, request_id)
        yield
    finally:
        sql(change, was, request_id)
        sql("ALTER TABLE audit_log ENABLE TRIGGER USER")


def without_id(r):
    """Status and body without the request id, to compare two answers."""
    body = r.json()
    assert body.pop("request_id", None), f"no request_id in {r.text}"
    return r.status_code, body
