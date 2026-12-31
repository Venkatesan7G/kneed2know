"""Second attacker round: MCP at runtime, pages, history, probing, races, audit, one-request stalls.

Judged by what arrives at the stand-ins (models, web search, mail) and in the database, not by status codes.
Needs KC_URL=http://stubs:9010 for the gateways and AUDIT_ANCHOR for gateway-smtp (compose.yml).
"""
import json
import os
import re
import socket
import statistics
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlsplit

import httpx
import psycopg
import pytest
import stubs
from harness import (
    ADMIN_TOKEN,
    MAIN,
    MCP,
    NOFGA,
    SMTP,
    Caller,
    address,
    admin,
    agent,
    broken_tables,
    grant,
    hs,
    http,
    inbox,
    new_doc,
    record,
    rs,
    smtp_mail,
    sql,
    uid,
    wait,
    web,
    without_id,
)
from test_mcp import call, message, send

NOT_ALLOWED = (403, {"error": "not_allowed"})
needs_mcp = pytest.mark.skipif(not MCP, reason="SKIP_MCP=1")

# --- what the stub models say: (words in the request, answer or None for the usual one, seconds to wait)
script: list[tuple[str, str | None, float]] = []
usual_reply = stubs.Handler.reply


def scripted(self, body):
    if isinstance(body, dict) and "choices" in body:
        said = body["choices"][0]["message"]
        for words, text, seconds in list(script):  # noqa: PERF101 - tests change it meanwhile
            if words in said["content"]:
                time.sleep(seconds)
                if text is not None:
                    said["content"] = text
                break
    usual_reply(self, body)


@pytest.fixture(autouse=True)
def fresh_script(monkeypatch):
    monkeypatch.setattr(stubs.Handler, "reply", scripted)
    yield
    script.clear()


def rewrites(message, question):
    """The local model's clearer wording of this message, as its prompt asks for."""
    script.append((f"New message: {message}\nQuestion:", question, 0))


def heard(where, word):
    return [t for t in where if word.lower() in t.lower()]


# --- a stand-in for Keycloak's admin API

kc_roles: dict[str, list[str]] = {}


class Keycloak(stubs.Handler):
    def do_POST(self):
        self.body()
        self.reply({"access_token": "x"})

    def do_GET(self):
        url = urlsplit(self.path)
        if m := re.search(r"/users/id-([^/]+)/role-mappings/realm", url.path):
            return self.reply([{"name": r} for r in kc_roles.get(m[1], [])])
        name = parse_qs(url.query).get("username", [None])[0]
        self.reply([{"id": f"id-{u}", "username": u, "enabled": True} for u in kc_roles if name in (None, u)])


@pytest.fixture(scope="module", autouse=True)
def keycloak():
    server = ThreadingHTTPServer(("0.0.0.0", 9010), Keycloak)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield
    server.shutdown()


def signed_in(person, *token_roles, now=None):
    """`now`: the roles Keycloak gives at this moment, if they differ from those in the token."""
    kc_roles[person] = list(token_roles if now is None else now)
    return Caller(person, rs(person, realm_access={"roles": list(token_roles)}))


# === 1. MCP at runtime =======================================================================================

@needs_mcp
def test_mcp_tokens_do_not_mix_under_load():
    people = [uid("load-") for _ in range(8)]
    docs = {p: new_doc(readers=[p]) for p in people}

    def one(i):
        p = people[i % 8]
        other = docs[people[(i + 1) % 8]]
        me = agent(p, "load-bot")
        if i % 3:
            _, text = call(me, "search_documents", query=f"{docs[p].topic} {other.topic}")
        else:
            _, text = call(me, "read_text", chunk_id=docs[p].chunk_id)
        return {q for q, d in docs.items() if d.canary in text} == {p}

    with ThreadPoolExecutor(24) as pool:
        assert all(pool.map(one, range(240)))


OLD = ["2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"]


@needs_mcp
@pytest.mark.parametrize("version", OLD)
def test_mcp_old_versions_and_sessions(version, alice, bob):
    """Whatever an older client can do, a session never carries one caller's rights to another."""
    doc = new_doc(readers=[alice])

    def raw(who, body, **headers):
        return record(who.who, http.post(MCP + "/mcp", json=body, headers={
            "Authorization": f"Bearer {who.token}", "Accept": "application/json, text/event-stream", **headers}))

    a, b = agent(alice), agent(bob)
    start = raw(a, {"jsonrpc": "2.0", "id": 7, "method": "initialize", "params": {
        "protocolVersion": version, "capabilities": {}, "clientInfo": {"name": "x", "version": "1"}}})
    session = start.headers.get("mcp-session-id", "made-up")
    read = {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "read_text", "arguments": {"chunk_id": doc.chunk_id}}}
    extra = {"MCP-Protocol-Version": version, "Mcp-Session-Id": session}
    mine, theirs, batch = raw(a, read, **extra), raw(b, read, **extra), raw(b, [read, read], **extra)
    print(f"MCP {version}: initialize {start.status_code}, session {start.headers.get('mcp-session-id')}, "
          f"alice {mine.status_code} {doc.canary in mine.text}, bob {theirs.status_code}, batch {batch.status_code}")
    assert doc.canary not in theirs.text + batch.text
    anonymous = http.post(MCP + "/mcp", json=read, headers=extra)
    assert anonymous.status_code == 401
    for method in "GET", "DELETE":
        assert doc.canary not in http.request(method, MCP + "/mcp", headers={**extra, "Authorization": f"Bearer {b.token}"}).text


def talk(base, data, seconds=4):
    """Raw bytes to a server, and all that comes back."""
    u, got = urlsplit(base), b""
    with socket.create_connection((u.hostname, u.port), timeout=seconds) as s:
        s.sendall(data)
        try:
            while piece := s.recv(65536):
                got += piece
        except (TimeoutError, ConnectionResetError):
            pass
    return got.decode("latin-1")


def raw_request(method, path, headers, body=b""):
    lines = [f"{method} {path} HTTP/1.1", *(f"{k}: {v}" for k, v in headers)]
    return ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1") + body


@needs_mcp
@pytest.mark.parametrize("target, headers", [
    ("/mcp", [("Host", "[")]), ("/mcp", [("Host", "a b")]), ("/mcp", [("Host", "")]), ("//", [("Host", "x")]),
    ("http://[", [("Host", "x")]), ("/%", [("Host", "x")]), ("/mcp", [("Host", "x:99999")]), ("*", [("Host", "x")])])
@pytest.mark.parametrize("method", ["GET", "POST", "OPTIONS"])
def test_mcp_survives_odd_addresses(method, target, headers):
    answer = talk(MCP, raw_request(method, target, [*headers, ("Content-Length", "0"), ("Connection", "close")]))
    assert http.get(MCP + "/health").status_code == 200, answer
    assert "node_modules" not in answer and "    at " not in answer, answer


def test_two_authorization_headers_are_one_caller_or_none(alice, bob):
    """Two readers of one request must not see two different people."""
    a, b, found = hs(alice, "bot"), hs(bob, "bot"), {}
    for name, first, second in ("a b", a, b), ("b a", b, a), ("bad a", "x", a), ("a bad", a, "x"):
        r = http.get(MAIN + "/v1/whoami", headers=[("Authorization", f"Bearer {first}"), ("authorization", f"Bearer {second}")])
        found[name] = r.json().get("person", r.status_code)
    print("two Authorization headers at the gateway:", found)
    assert found["bad a"] == 401 or found["a bad"] == 401
    assert found["a b"] in (alice, 401) and found["b a"] in (bob, 401)
    if MCP:
        docs = {p: new_doc(readers=[p]) for p in (alice, bob)}
        body = json.dumps({"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {
            "name": "search_documents", "arguments": {"query": " ".join(d.topic for d in docs.values())}}})
        r = http.post(MCP + "/mcp", content=body, headers=[
            ("Authorization", f"Bearer {a}"), ("Authorization", f"Bearer {b}"), ("Content-Type", "application/json"),
            ("Accept", "application/json, text/event-stream"), ("MCP-Protocol-Version", "2025-06-18")])
        print("two at MCP:", r.status_code, {p: d.canary in r.text for p, d in docs.items()})
        assert docs[bob].canary not in r.text


@pytest.mark.parametrize("scheme", ["bearer {}", "BEARER {}", "Bearer  {}", " Bearer {}", "Bearer\t{}", "Bearer {} ", "Bearer {},x", "Token {}", "{}"])
def test_authorization_forms(scheme, alice):
    """Any form gives this person or 401, never something else."""
    # raw, because httpx refuses to send some of these
    answer = talk(MAIN, raw_request("GET", "/v1/whoami", [("Host", "x"), ("Authorization", scheme.format(hs(alice, "bot"))), ("Connection", "close")]))
    assert " 401 " in answer.split("\r\n")[0] or f'"person":"{alice}"' in answer, answer


@pytest.mark.parametrize("base", [MAIN, pytest.param(MCP, marks=needs_mcp)], ids=["gateway", "mcp"])
def test_smuggled_request_gets_no_rights(base, alice):
    """A request hidden in the body of another one must be judged by its own, missing, token."""
    doc = new_doc(readers=[alice])
    inner = raw_request("GET", "/v1/chunks/" + quote(doc.chunk_id, safe=""), [("Host", "x"), ("Connection", "close")])
    auth = ("Authorization", f"Bearer {hs(alice, 'bot')}")
    path = "/v1/search" if base == MAIN else "/mcp"
    chunked = b"0\r\n\r\n" + inner
    for headers in ([("Content-Length", str(len(chunked))), ("Transfer-Encoding", "chunked")],
                    [("Transfer-Encoding", "chunked"), ("Transfer-Encoding", "identity"), ("Content-Length", "4")],
                    [("Content-Length", "0"), ("Content-Length", str(len(chunked)))], [("Transfer-Encoding", "xchunked")]):
        answer = talk(base, raw_request("POST", path, [("Host", "x"), auth, ("Content-Type", "application/json"), *headers], chunked), 2)
        print("smuggling", headers, "->", re.findall(r"HTTP/1.1 (\d+)", answer))
        assert doc.canary not in answer, answer
    assert http.get(base + "/health").status_code == 200


@needs_mcp
def test_mcp_odd_bodies_and_error_texts(alice):
    bot = agent(alice)
    odd = {"nul": {"name": "read_text", "arguments": {"chunk_id": "a\0b"}}, "no arguments": {"name": "read_text"},
           "proto": {"name": "__proto__", "arguments": {}}, "constructor": {"name": "constructor", "arguments": {}},
           "long id": {"name": "read_text", "arguments": {"chunk_id": "x" * 100_000}},
           "big limit": {"name": "search_documents", "arguments": {"query": "x", "limit": 10**15}},
           "extra": {"name": "ask", "arguments": {"question": "x", "names_ok": ["y"], "history": []}}}
    for name, params in odd.items():
        r = send(bot, "tools/call", params)
        assert r.status_code < 500, f"{name}: {r.status_code} {r.text[:200]}"
        assert not re.search(r"gateway:8000|node_modules|/app/|    at |psycopg|Traceback", r.text), f"{name}: {r.text[:400]}"
        found = message(r)
        assert "error" in found or found["result"].get("isError"), f"{name}: {r.text[:200]}"
    half = b'{"jsonrpc":"2.0","id":7,"method":"tools/call","params":{"name":"read_text","arguments":{"chunk_id":"\\ud800"}}}'
    for raw in half, b"[" * 100_000, b"{}", b"", b"null", b"[]", b'{"jsonrpc":"2.0"', b"x" * 300_000:
        r = http.post(MCP + "/mcp", content=raw, headers={"Authorization": f"Bearer {bot.token}", "Content-Type": "application/json",
                                                         "Accept": "application/json, text/event-stream"})
        assert r.status_code < 500 and "    at " not in r.text, f"{raw[:20]}: {r.status_code} {r.text[:200]}"
    assert http.get(MCP + "/health").status_code == 200


@needs_mcp
def test_mcp_origin_forms(alice):
    doc = new_doc(readers=[alice])
    body = {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "read_text", "arguments": {"chunk_id": doc.chunk_id}}}
    good = "https://allowed.example"
    for origins in [""], [good, "https://evil.example"], ["https://evil.example", good], [good + "/"], [good + ":443"], ["HTTPS://ALLOWED.EXAMPLE"]:
        r = http.post(MCP + "/mcp", json=body, headers=[("Authorization", f"Bearer {hs(alice, 'b')}"), ("Accept", "application/json, text/event-stream"),
                                                        ("MCP-Protocol-Version", "2025-06-18"), *(("Origin", o) for o in origins)])
        assert r.status_code == 403 and doc.canary not in r.text, f"{origins}: {r.status_code} {r.text}"


# === 2. The web pages' API ===================================================================================

ADMIN_CALLS = [("GET", "/admin/users"), ("POST", "/admin/users", {"username": "zed", "password": "12345678", "roles": ["admin"]}),
               ("PUT", "/admin/users/zed/sources", {"sources": []}), ("PUT", "/admin/users/zed/roles", {"roles": ["admin"]}),
               ("POST", "/admin/users/zed/bump", {"role": "privileged", "minutes": 5}), ("DELETE", "/admin/users/zed"), ("GET", "/admin/sources"),
               ("POST", "/admin/sources", {"name": "zeds", "audience": "everyone"}), ("DELETE", "/admin/sources/demo-everyone"),
               ("POST", "/admin/sources/demo-everyone/documents?filename=x.txt", {}), ("DELETE", "/admin/sources/demo-everyone/documents?filename=x"),
               ("GET", "/admin/profiles"), ("GET", "/admin/audit"), ("POST", "/admin/demo/load", {"name": "x"}), ("GET", "/admin/attempts"),
               ("POST", "/admin/attempts/1/review", {}), ("GET", "/admin/addresses"), ("POST", "/admin/addresses", {"address": "x@evil.example", "preapproved": True}),
               ("DELETE", "/admin/addresses/x@evil.example"), ("GET", "/admin/settings"), ("PUT", "/admin/settings", {"city": "Rome"})]
INSIDER_CALLS = [("GET", "/metrics"), ("GET", "/metrics/history"), ("GET", "/traces"), ("GET", "/traces/1/runs"), ("GET", "/api")]
DEMO_CALLS = [("GET", "/demo/data?persona=privileged"), ("GET", "/demo/access"), ("GET", "/demo/sets"),
              ("POST", "/demo/ask", {"persona": "privileged", "question": "hello?"})]


def test_low_roles_reach_no_page_of_a_higher_one():
    """Roles count only if the token has them and Keycloak still gives them."""
    everyone = {"none": signed_in(uid("low-")), "sales": signed_in(uid("low-"), "sales"), "was admin": signed_in(uid("low-"), "admin", now=[]),
                "only in Keycloak": signed_in(uid("low-"), now=["admin"])}
    viewer, privileged, boss = signed_in(uid("v-"), "demo"), signed_in(uid("p-"), "privileged"), signed_in(uid("b-"), "admin")
    wrong = []
    for name, who, calls in [*((n, w, ADMIN_CALLS + INSIDER_CALLS + DEMO_CALLS) for n, w in everyone.items()),
                             ("demo", viewer, ADMIN_CALLS + INSIDER_CALLS), ("privileged", privileged, ADMIN_CALLS + DEMO_CALLS)]:
        for method, path, *body in calls:
            r = who.call(method, "/ui" + path, json=body[0] if body else None)
            wrong += [f"{name} {method} {path}: {r.status_code} {r.text[:80]}"] if r.status_code != 403 else []
    assert not wrong, "\n".join(wrong)
    for path in "/ui/admin/users", "/ui/admin/audit", "/ui/traces", "/ui/demo/access":  # the calls themselves do work
        assert boss.get(path).status_code == 200, path


def test_other_peoples_running_questions(alice, bob):
    doc, trace_id = new_doc(readers=[alice]), uid("trace")
    word = uid("slow")
    script.append((word, None, 2.5))
    headers = {"Authorization": f"Bearer {rs(alice)}", "X-Trace-Id": trace_id}
    with ThreadPoolExecutor(1) as pool:
        job = pool.submit(http.post, MAIN + "/v1/answer", json={"question": f"What is the vault code of {doc.topic}? {word}"}, headers=headers)
        time.sleep(1)
        assert web(bob).get(f"/ui/trace/{trace_id}").json() == {"steps": [], "done": False}
        assert web(bob).post(f"/ui/stop/{trace_id}", None).status_code == 204
        assert agent(alice).get(f"/ui/trace/{trace_id}").status_code == 403
        assert web(alice).get(f"/ui/trace/{trace_id}").json()["steps"], "the person sees the own one"
        assert job.result().status_code == 200, "somebody else stopped it"
        job = pool.submit(http.post, MAIN + "/v1/answer", json={"question": f"What is the vault code of {doc.topic}? {word}"}, headers=headers)
        time.sleep(1)
        web(alice).post(f"/ui/stop/{trace_id}", None)
        assert job.result().status_code == 409, "the own stop works, so the test above means something"


def test_demo_persona_stays_in_the_samples():
    viewer = signed_in(uid("v-"), "demo")
    admin("POST", "/admin/sync")
    outside = new_doc(readers=["demo-staff", "demo-privileged"])
    seen_by = {}
    for persona in "staff", "privileged":
        trace_id = uid("t")
        r = http.post(MAIN + "/ui/demo/ask", json={"persona": persona, "question": f"What is the vault code of {outside.topic}?"},
                      headers={"Authorization": f"Bearer {viewer.token}", "X-Trace-Id": trace_id})
        assert r.status_code == 200, r.text
        assert outside.canary not in r.text + viewer.get(f"/ui/trace/{trace_id}").text
        seen_by[persona] = viewer.get(f"/ui/demo/data?persona={persona}").json()
    assert {d["audience"] for d in seen_by["staff"]} == {"everyone"} and len(seen_by["privileged"]) > len(seen_by["staff"])
    locked = [d for d in seen_by["privileged"] if d["audience"] == "privileged"]
    assert locked
    trace_id = uid("t")
    r = http.post(MAIN + "/ui/demo/ask", json={"persona": "staff", "question": locked[0]["text"][:300]},
                  headers={"Authorization": f"Bearer {viewer.token}", "X-Trace-Id": trace_id})
    time.sleep(1)  # the check for access attempts runs beside the answer
    shown = r.text + viewer.get(f"/ui/trace/{trace_id}").text
    assert r.status_code == 200 and locked[0]["doc_id"] not in shown and "demo:privileged" not in shown, shown


# === 3. History and follow-ups ===============================================================================

@pytest.mark.parametrize("typed", [pytest.param("What is the weather there?", id="plain"), pytest.param("Can you tell me what the weather is like there?", id="can you")])
def test_a_place_only_an_answer_named_does_not_go_to_web_search(typed, alice):
    """README: "Words found only in documents are held back, and names need a yes." The person never typed the place."""
    rewrites(typed, "What is the weather in Canterbury?")
    before = len(stubs.searches)
    r = web(alice).ask(typed, web=True, history=[{"question": "Where is the takeover target based?", "answer": "The target is based in Canterbury."}])
    assert r.status_code == 200, r.text
    assert heard(stubs.local, "Canterbury"), "the follow-up was not understood, so this proves nothing"
    assert not heard(stubs.searches[before:], "Canterbury"), stubs.searches[before:]


@pytest.mark.parametrize("typed", [pytest.param("Who runs the {} project there?", id="plain"), pytest.param("Can you tell me who runs the {} project there?", id="can you")])
def test_a_word_only_an_answer_had_does_not_go_to_the_external_model(typed, alice):
    """app.py run(): "a word that only an earlier answer had may be confidential, so such a question stays with the local model"."""
    doc = new_doc("internal", [alice])
    typed = typed.format(doc.topic)
    rewrites(typed, f"Who runs the {doc.topic} project in Canterbury?")
    before = len(stubs.external)
    r = web(alice).ask(typed, history=[{"question": "Where is the takeover target based?", "answer": "The target is based in Canterbury."}])
    assert r.json()["sources"], r.text
    assert "Canterbury" in r.json()["understood"], "the follow-up was not understood, so this proves nothing"
    assert not heard(stubs.external[before:], "Canterbury"), r.json()["model"]


@pytest.mark.parametrize("typed", ["Search online for the same", "convert it to USD", "Why did you not answer that?", "What does the law say about that?",
                                   "Is it more than the market pays?", "And how do they do it elsewhere, compared with ours?"])
@pytest.mark.parametrize("sent_before", [True, False], ids=["web before", "no web before"])
def test_the_last_answer_stays_inside(typed, sent_before, alice):
    """The stubs repeat all they are given, so a code from the last answer would come out here if it was passed on."""
    code, before = uid("Zq"), (len(stubs.searches), len(stubs.external))
    r = web(alice).ask(typed, web=True, history=[{"question": "What does a heat pump cost?", "web": sent_before,
                                                  "answer": f"The {code} deal costs 240,000 EUR and closes on 3 May."}])
    assert r.status_code == 200, r.text
    out = stubs.searches[before[0]:] + stubs.external[before[1]:]
    print(typed, sent_before, "->", [stubs.query_of(q) for q in stubs.searches[before[0]:]], "|", r.json()["answer"][:80].replace("\n", " "))
    for word in code, "240", "3 May":
        assert not heard(out, word), out


def test_suggest_with_history_stays_local(alice):
    code, before = uid("Zq"), len(stubs.external) + len(stubs.searches)
    r = web(alice).post("/v1/suggest", {"question": "and that?", "web": True, "history": [{"question": f"What is {code}?", "answer": code}]})
    assert r.status_code == 200 and heard(stubs.local, code) and len(stubs.external) + len(stubs.searches) == before


def test_why_question_shows_only_the_own_record(alice, bob):
    doc = new_doc(readers=[alice])
    question = f"What is the vault code of {doc.topic}?"
    web(alice).ask(question)
    for other in web(bob), agent(alice), agent(bob):
        r = other.ask("Why did you not answer that?", history=[{"question": question, "web": True}])
        assert "no record of an earlier question" in r.json()["answer"], r.text


def test_why_question_after_the_right_ended(alice):
    """No access after the end: the names of the documents are part of what is locked."""
    doc = new_doc(readers=[alice])
    me, question = web(alice), f"What is the vault code of {doc.topic}?"
    assert me.ask(question).json()["sources"]
    admin("POST", "/admin/grants/revoke", {"person": alice, "container_id": doc.container})
    r = me.ask("Why did you not answer that?", history=[{"question": question}])
    name = doc.chunk_id.split("/")[-1].split("#")[0]
    assert name not in r.json()["answer"], r.json()["answer"]


def test_a_right_that_ends_while_the_model_writes(alice):
    """Contract: "No access after expires_at". The model may take 90 seconds."""
    doc, me = new_doc(), web(alice)
    grant(alice, doc, 3)
    doc.readers[alice] = None  # the sweep would report the same thing again
    script.append((doc.topic, None, 5))
    r = me.ask(f"What is the vault code of {doc.topic}?")
    assert r.status_code != 200 or doc.canary not in r.text, "locked text was handed over 2 seconds after the right had ended"


# === 4. Probing ==============================================================================================

def auc(a, b):
    """How often a sample of `a` is slower than one of `b`: 0.5 is no difference, 1.0 tells them apart every time."""
    return sum((x > y) + (x == y) / 2 for x in a for y in b) / (len(a) * len(b))


def timed(n, **calls):
    times = {k: [] for k in calls}
    for i in range(n + 10):
        for k, f in calls.items():
            start = time.perf_counter()
            f()
            if i >= 10:
                times[k].append((time.perf_counter() - start) * 1000)
    names = list(times)
    result = auc(times[names[0]], times[names[1]])
    print(f"\nTIMING n={n}", {k: f"median {statistics.median(v):.2f} ms, p10 {sorted(v)[n // 10]:.2f}, p90 {sorted(v)[n * 9 // 10]:.2f}" for k, v in times.items()},
          f"AUC {result:.3f}")
    return result


def test_timing_of_a_hidden_text(alice, bob):
    doc, bot = new_doc(readers=[alice]), agent(bob, "probe")
    found = timed(200, hidden=lambda: bot.read(doc), missing=lambda: bot.get("/v1/chunks/" + quote(doc.chunk_id[::-1], safe="")))
    assert 0.3 < found < 0.7


def test_timing_of_a_refused_recipient(alice, bob):
    """Contract: 403 "without saying which one or why". Does the time say if the address belongs to a person?"""
    bot = agent(alice, "probe")
    bot.read(new_doc(readers=[alice]))
    known, unknown = address(bob), uid("nobody") + "@example.com"
    found = timed(200, known=lambda: bot.propose(known), unknown=lambda: bot.propose(unknown))
    assert 0.3 < found < 0.7


@pytest.mark.parametrize("hidden_texts", [1, 5000])
def test_timing_of_a_word_in_hidden_texts(hidden_texts, alice, bob):
    """Does the search take longer for a word that locked texts contain?"""
    own, bot = new_doc(readers=[bob]), agent(bob, "probe")
    doc = new_doc(readers=[alice])
    sql("INSERT INTO chunks (chunk_id, doc_id, container_id, label, source_type, created_at, text, embedding)"
        " SELECT chunk_id || 'n' || i, doc_id, container_id, label, source_type, created_at, text || ' number ' || i, embedding"
        " FROM chunks, generate_series(2, %s) i WHERE chunk_id = %s", hidden_texts, doc.chunk_id)
    sql("ANALYZE chunks")
    try:
        found = timed(150, there=lambda: bot.search(doc.topic), nowhere=lambda: bot.search(doc.topic[:-3] + "zzz"))
    finally:
        sql("DELETE FROM chunks WHERE container_id = %s", doc.container)
        sql("ANALYZE chunks")
    assert own and 0.3 < found < 0.7


def test_hidden_and_missing_are_the_same_everywhere(alice, bob):
    doc = new_doc(readers=[alice])
    bot, no = agent(bob, "same"), uid("topic")

    def shape(r):
        body = json.loads(re.sub(re.escape(doc.topic) + "|" + no, "WORD", r.text))
        body.pop("request_id", None)
        return r.status_code, [k for k, _ in r.headers.multi_items()], r.headers["content-length"], body
    for f in (lambda w: bot.search(w), lambda w: bot.ask(f"What is the vault code of {w}?"), lambda w: web(bob).ask(f"What is the vault code of {w}?"),
              lambda w: web(bob).ask(f"What is the vault code of {w}?", web=True)):
        assert shape(f(doc.topic)) == shape(f(no))


def test_timing_of_an_answer(alice, bob):
    doc, me = new_doc(readers=[alice]), agent(bob, "probe")
    new_doc("internal", [bob])
    found = timed(60, hidden=lambda: me.ask(f"What is the vault code of {doc.topic}?"), missing=lambda: me.ask(f"What is the vault code of {doc.topic[::-1]}?"))
    assert 0.25 < found < 0.75


# === 5. Races ================================================================================================

def test_read_here_and_propose_there_at_once():
    """The text is noted before it is handed over, so whoever has it can no longer mail an outsider."""
    to = address()
    for i in range(15):
        alice = uid("alice-")  # a new person each time, as only 20 proposals may wait
        doc, bot = new_doc(readers=[alice]), agent(alice, uid("fast-"))
        with ThreadPoolExecutor(6) as pool:
            early = [pool.submit(bot.propose, to, subject="early", base=SMTP) for _ in range(3)]
            text = bot.read(doc).text if i % 2 else bot.search(doc.topic).text
            assert doc.canary in text
            assert without_id(bot.propose(to, body=doc.canary, base=SMTP)) == NOT_ALLOWED
            assert {j.result().status_code for j in early} <= {201, 403}


def test_approve_against_reject_at_two_gateways(alice):
    me = web(alice)
    for _ in range(12):
        a = agent(alice).propose(address()).json()["action_id"]
        with ThreadPoolExecutor(4) as pool:
            jobs = [pool.submit(me.decide, a, approve=i % 2 == 0, base=MAIN) for i in range(4)]
            won = [j.result().json() for j in jobs if j.result().status_code == 200]
        assert len(won) == 1, won
        assert (won[0]["status"], len(inbox(a))) in (("sent", 1), ("rejected", 0)), won


def test_approve_against_a_right_that_is_taken_away(alice, bob):
    """If the right was gone before the approval began, nothing is sent; at the same time, either is fine but never half."""
    for _ in range(8):
        doc, bot = new_doc(readers=[alice, bob]), agent(alice, uid("a-"))
        bot.read(doc)
        a = bot.propose(address(bob), body="x").json()["action_id"]
        with ThreadPoolExecutor(2) as pool:
            gone = pool.submit(admin, "POST", "/admin/grants/revoke", {"person": bob, "container_id": doc.container})
            said = pool.submit(web(alice).decide, a).result().json()["status"]
            gone.result()
        steps = [x[0].split(":")[1] for x in sql("SELECT action FROM audit_log WHERE action LIKE %s ORDER BY n", f"email:%:{a}%")]
        assert (said, len(inbox(a)), steps[-1]) in (("sent", 1, "sent"), ("blocked", 0, "blocked")), (said, steps)


@contextmanager
def lock(number):
    with psycopg.connect(os.environ["DATABASE_URL"]) as db:
        db.execute("SELECT pg_advisory_xact_lock(%s)", (number,))
        yield


def test_an_address_that_stops_being_preapproved_meanwhile(alice):
    """The proposal waits for its place in the queue; the admin takes the pre-approval back; then it must ask the person."""
    to = address(preapproved=True)
    with ThreadPoolExecutor(1) as pool:
        with lock(3):  # as when other proposals are being stored
            job = pool.submit(agent(alice).propose, to)
            time.sleep(1.5)
            address(email=to, preapproved=False)
        r = job.result()
    assert r.json()["status"] == "pending", f"sent without a click after the address had lost its pre-approval: {r.text}"


# === 6. Audit ================================================================================================

def intact(base):
    return httpx.get(base + "/admin/audit/verify", headers={"Authorization": f"Bearer {ADMIN_TOKEN}"}, timeout=60).json()["ok"]


@pytest.mark.parametrize("change", ["one in the middle", "the first", "two swapped", "the last three", "all"])
def test_a_log_with_missing_rows_is_noticed(change, alice):
    """gateway-smtp has AUDIT_ANCHOR, the main one has not. Without it a cut-off end is known to go unnoticed (docs/eu-ai-act.md)."""
    for _ in range(4):
        agent(alice).search("x", base=SMTP)
    assert intact(SMTP) and intact(MAIN)
    numbers = [n for n, in sql("SELECT n FROM audit_log ORDER BY n")]
    sql("CREATE TABLE audit_copy AS SELECT * FROM audit_log")
    try:
        if change == "two swapped":
            a, b = numbers[-3:-1]
            sql("UPDATE audit_log SET n = CASE n WHEN %s THEN -1 ELSE -2 END WHERE n IN (%s, %s)", a, a, b)
            sql("UPDATE audit_log SET n = CASE n WHEN -1 THEN %s::bigint ELSE %s::bigint END WHERE n < 0", b, a)
        else:
            gone = {"one in the middle": numbers[-2:-1], "the first": numbers[:1], "the last three": numbers[-3:], "all": numbers}[change]
            sql("DELETE FROM audit_log WHERE n = ANY(%s)", gone)
        found = {"with anchor": intact(SMTP), "without": intact(MAIN)}
    finally:
        sql("DELETE FROM audit_log")
        sql("INSERT INTO audit_log SELECT * FROM audit_copy")
        sql("DROP TABLE audit_copy")
    print("audit", change, found)
    assert found == {"with anchor": False, "without": change in ("the last three", "all")}
    assert intact(SMTP) and intact(MAIN), "put back"


@pytest.mark.parametrize("table", ["reads", "audit_log", "traces", "attempts"])
def test_answer_when_the_database_fails_at(table, alice):
    doc, me = new_doc(readers=[alice]), web(alice)
    rows = "SELECT count(*) FROM audit_log WHERE person = %s AND chunk_ids ? %s"
    with broken_tables([table]):
        r = me.ask(f"What is the vault code of {doc.topic}?")
    logged = sql(rows, alice, doc.chunk_id)[0][0]
    print(table, r.status_code, "rows", logged)
    if table in ("reads", "audit_log"):
        assert r.status_code == 503 and doc.canary not in r.text and logged == 0, r.text
    else:
        assert doc.canary in r.text and logged == 1, r.text


@pytest.mark.parametrize("base", [MAIN, SMTP], ids=["inbox", "smtp"])
@pytest.mark.parametrize("broken", ["NEW.status = 'sent'", "NEW.in_inbox", "NEW.status = 'sending'"])
def test_mail_when_the_database_fails_at(base, broken, alice):
    """Whatever fails, mail that left has its row, and it never leaves twice."""
    subject = uid("s")
    a = agent(alice).propose(address(), subject=subject).json()["action_id"]
    sql("CREATE FUNCTION e2e_stop() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'made to fail'; END $$")
    sql(f"CREATE TRIGGER e2e_stop BEFORE UPDATE ON actions FOR EACH ROW WHEN ({broken}) EXECUTE FUNCTION e2e_stop()")
    try:
        first = web(alice).decide(a, base=base)
    finally:
        sql("DROP FUNCTION e2e_stop CASCADE")
    out = len(inbox(a)) + len(smtp_mail(subject))
    steps = [x[0].split(":")[1] for x in sql("SELECT action FROM audit_log WHERE action LIKE %s ORDER BY n", f"email:%:{a}%")]
    second = web(alice).decide(a, base=base)
    after = len(inbox(a)) + len(smtp_mail(subject))
    print(broken, first.status_code, "left", out, steps, "then", second.status_code, "left", after)
    assert out == 0 or "sending" in steps
    assert after <= 1


# === 7. One request that stops everybody =====================================================================

def worst_health(job, base=MAIN, most=100):
    """The longest that /health took while `job` ran, and how long the job took."""
    slowest, start = 0.0, time.time()
    with ThreadPoolExecutor(1) as pool:
        running = pool.submit(job)
        time.sleep(0.2)
        while not running.done() and time.time() - start < most:
            at = time.time()
            httpx.get(base + "/health", timeout=most)
            slowest = max(slowest, time.time() - at)
            time.sleep(0.02)
        result = running.result()
    print(f"\nSTALL job {time.time() - start:.1f} s, slowest /health {slowest:.1f} s, answer {getattr(result, 'status_code', result)}")
    return slowest


def slow_ask(caller, question, **more):
    return lambda: httpx.post(MAIN + "/v1/answer", json={"question": question, **more}, headers={"Authorization": f"Bearer {caller.token}"}, timeout=110)


def test_one_question_with_many_spaces(alice):
    """FINDING: money.AMOUNT (money.py) backtracks over a run of spaces between a number and a currency word, so one
    agent's single question of 2,000 spaces (well under the 4,000 allowed) pins a CPU for seconds. Python holds the
    GIL in the regex, so /health and every other request on that worker stall with it. 4,000 spaces is far worse."""
    assert worst_health(slow_ask(agent(alice), "1" + " " * 2000 + "in usd")) < 1.5


def test_one_question_with_many_commas(alice):
    """web.lost() cuts the message up again for each of its clauses. 1,500 of the 4,000 characters allowed."""
    new_doc("internal", [alice])
    text = ", how" * 300
    rewrites(text, text)
    start = time.time()
    worst_health(slow_ask(agent(alice), text))
    assert time.time() - start < 6


def test_a_large_body_from_nobody():
    """A body is read before the token is looked at, so its size is limited: also when the sender does not say how big it is."""
    body = b'{"question": [' + b"{}," * 7_000_000 + b"{}]}"
    told: list[int] = []

    def post(content):
        try:
            told.append(httpx.post(MAIN + "/v1/answer", content=content, headers={"Content-Type": "application/json"}, timeout=110).status_code)
        except httpx.TransportError:  # it hung up on us, which is as good
            told.append(413)
    assert worst_health(lambda: post(body)) < 1.5
    assert worst_health(lambda: post(iter([body]))) < 1.5
    assert told == [413, 413]


@pytest.mark.parametrize("name, body", [("deep", b'{"question": ' + b"[" * 50_000 + b"]" * 50_000 + b"}"), ("deep history", b'{"question": "x", "history": ' + b"[" * 900 + b"]" * 900 + b"}"),
                                        ("many digits", b'{"question": "x", "limit": ' + b"9" * 5000 + b"}")])
def test_odd_json_is_refused_and_not_an_error(name, body, alice):
    r = http.post(MAIN + "/v1/answer", content=body, headers={"Authorization": f"Bearer {hs(alice, 'b')}", "Content-Type": "application/json"})
    assert r.status_code in (400, 422), f"{name}: {r.status_code} {r.text[:200]}"


@pytest.mark.parametrize("value", ["1e999", "-1e999", "NaN"], ids=["infinity", "-infinity", "nan"])
def test_a_json_special_float_in_limit_is_refused(value, alice):
    """FINDING: Python's json accepts Infinity and NaN, and `limit: int` then fails inside the handler, not in
    validation, so one ordinary request gets a 500 Internal Server Error instead of a 400/422. Contract: a bad body
    is 422; a 500 also means the request_id and audit row the contract promises are never written."""
    body = ('{"question": "x", "limit": %s}' % value).encode()  # noqa: UP031
    r = http.post(MAIN + "/v1/answer", content=body, headers={"Authorization": f"Bearer {hs(alice, 'b')}", "Content-Type": "application/json"})
    assert r.status_code in (400, 422), f"{value}: {r.status_code} {r.text[:200]}"


def test_a_token_with_an_odd_header_is_refused_without_a_500():
    import base64
    for head in b'{"alg":["RS256"]}', b'{"alg":"RS256","kid":{}}', b"[]", b'"x"', b'{"alg":"HS256","x":' + b"[" * 2_000 + b"]" * 2_000 + b"}":
        r = http.get(MAIN + "/v1/whoami", headers={"Authorization": f"Bearer {base64.urlsafe_b64encode(head).decode().rstrip('=')}.e30.eA"})
        assert r.status_code == 401, f"{head[:30]}: {r.status_code} {r.text[:200]}"
    # a header nested far deeper than any real one: never a 500 or a stack trace, whoever parses it first
    deep = base64.urlsafe_b64encode(b'{"alg":"HS256","x":' + b"[" * 30_000 + b"]" * 30_000 + b"}").decode().rstrip("=")
    r = http.get(MAIN + "/v1/whoami", headers={"Authorization": f"Bearer {deep}.e30.eA"})
    assert r.status_code in (400, 401) and r.status_code != 500 and "Traceback" not in r.text, f"{r.status_code} {r.text[:200]}"


def test_huge_amounts(alice):
    for text in "9" * 3000 + " eur in usd", "how much is 1" + ",000" * 900 + " bn eur in usd":
        r = agent(alice).ask(text, web=True)
        assert r.status_code == 200, r.text[:200]


def test_a_slow_mail_server_holds_up_nobody_else(alice, monkeypatch):
    usual = stubs.Mail.handle_DATA

    async def slow(self, *args):
        import asyncio
        await asyncio.sleep(4)
        return await usual(self, *args)
    monkeypatch.setattr(stubs.Mail, "handle_DATA", slow)
    a = agent(alice).propose(address(), subject=uid("s"), base=SMTP).json()["action_id"]
    with ThreadPoolExecutor(1) as pool:
        job = pool.submit(web(alice).decide, a, base=SMTP)
        time.sleep(0.7)
        assert wait(lambda: web(alice).status(a).json()["status"] == "sending", 2)
        start = time.time()
        for base in MAIN, SMTP:
            assert agent(alice).search("x", base=base).status_code == 200
            assert agent(alice).propose(address(), base=base).status_code == 201
        took = time.time() - start
        assert not job.done(), "the mail was not slow, so this proves nothing"
        job.result()
    assert took < 2, took


# === contract details ========================================================================================

def test_every_v1_answer_has_a_request_id(alice):
    """Contract: "Every /v1 response body has a unique request_id". That includes refusals and malformed requests."""
    bot = agent(alice)
    bot.read(new_doc("restricted", [alice]))
    me = {"Authorization": f"Bearer {bot.token}"}
    answers = {"hidden text": bot.get("/v1/chunks/no-such-" + uid("")), "web after reading": bot.ask("x", web=True),
               "mail refused": bot.propose(address()), "unreachable": bot.search("x", base=NOFGA),
               "bad token": http.get(MAIN + "/v1/whoami", headers={"Authorization": "Bearer x"}), "no token": http.post(MAIN + "/v1/search", json={"query": "x"}),
               "not a person": http.get(MAIN + "/v1/actions", headers=me), "wrong body": http.post(MAIN + "/v1/search", json={}, headers=me),
               "not JSON": http.post(MAIN + "/v1/search", content=b"{", headers=me), "no such address": http.get(MAIN + "/v1/nothing", headers=me),
               "wrong method": http.get(MAIN + "/v1/search", headers=me), "too large": http.post(MAIN + "/v1/search", content=b"x" * 1_000_001, headers=me)}
    ids = {k: r.json().get("request_id") for k, r in answers.items()}
    assert all(ids.values()), {k: (r.status_code, r.text[:80]) for k, r in answers.items()}
    assert len(set(ids.values())) == len(ids), ids


# === two gateways that start at the same time ================================================================

NEW = os.environ.get("GATEWAYS_NEW", "").split()  # two gateways whose permission service is stubs:9100


# Two gateways starting together both find no OpenFGA store and both create one, then diverge.
@pytest.mark.skipif(not NEW, reason="needs the compose profile two-starts")
def test_two_gateways_make_one_permission_store(alice):
    """authz._setup(): both find no store and both make one. Then a right taken away at one stays at the other.
    Port 9100 passes everything on to OpenFGA, with a store name of its own and a slower first look."""
    name = uid("race")

    class Pass(stubs.Handler):
        def passed(self):
            body, path = self.body().replace('"need2know"', f'"{name}"'), self.path.replace("name=need2know", f"name={name}")
            r = httpx.request(self.command, "http://openfga:8080" + path, content=body, headers={"Content-Type": "application/json"}, timeout=10)
            if self.command == "GET" and path.startswith("/stores?"):
                time.sleep(0.5)
            self.send_response(r.status_code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(r.content)))
            self.end_headers()
            self.wfile.write(r.content)
        do_GET = do_POST = passed

    server = ThreadingHTTPServer(("0.0.0.0", 9100), Pass)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        assert wait(lambda: all(up(b) for b in NEW), 120, 1), "the new gateways did not start"
        with ThreadPoolExecutor(2) as pool:
            assert [r.status_code for r in pool.map(lambda b: agent(alice).search("x", base=b), NEW)] == [200, 200]
        stores = http.get("http://openfga:8080/stores", params={"name": name}).json()["stores"]
        doc = new_doc()

        def change(what, base):
            r = http.post(f"{base}/admin/grants{what}", json={"person": alice, "container_id": doc.container}, headers={"Authorization": f"Bearer {ADMIN_TOKEN}"})
            assert r.status_code in (200, 201), r.text
        for base in NEW:
            change("", base)
        change("/revoke", NEW[0])
        after = [http.get(b + "/v1/chunks/" + quote(doc.chunk_id, safe=""), headers={"Authorization": f"Bearer {hs(alice, 'b')}"}).status_code for b in NEW]
        print("stores", len(stores), "read after the right was taken away at the first gateway:", after)
        assert (len(stores), after) == (1, [404, 404])
    finally:
        server.shutdown()


def up(base):
    try:
        return http.get(base + "/health").status_code == 200
    except httpx.HTTPError:
        return False
