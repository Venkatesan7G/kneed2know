"""The MCP server, spoken to as the 2026-07-28 specification describes: no handshake, every request on its own."""
import json
import re

import pytest
import stubs
from harness import ISSUER, MCP, WEB, Caller, address, agent, hs, http, inbox, new_doc, record, sql, uid, wait, web

pytestmark = pytest.mark.skipif(not MCP, reason="SKIP_MCP=1: the MCP server is not part of this run")
VERSION = "2026-07-28"
TOOLS = {"search_documents", "read_text", "ask", "propose_email", "email_status"}
METHODS = ["server/discover", "tools/list", "tools/call", "initialize", "no/such/method"]


@pytest.fixture(scope="module", autouse=True)
def mcp_is_up():
    def answers():
        try:
            return http.get(MCP + "/.well-known/oauth-protected-resource").status_code == 200
        except Exception:
            return False
    assert wait(answers, 60, 0.5), "the MCP server does not answer"


def send(caller, method, params=None, headers=None, version=VERSION):
    params = {**(params or {}), "_meta": {"io.modelcontextprotocol/protocolVersion": version,
                                          "io.modelcontextprotocol/clientInfo": {"name": "e2e", "version": "1"},
                                          "io.modelcontextprotocol/clientCapabilities": {}}}
    head = {"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": version, "Mcp-Method": method}
    if method == "tools/call":
        head["Mcp-Name"] = params.get("name", "")
    if caller.token:
        head["Authorization"] = f"Bearer {caller.token}"
    return record(caller.who, http.post(MCP + "/mcp", headers={**head, **(headers or {})}, json={
        "jsonrpc": "2.0", "id": 7, "method": method, "params": params}))


def message(r):
    """The JSON-RPC answer, sent as plain JSON or as an event stream."""
    if r.headers.get("content-type", "").startswith("text/event-stream"):
        events = [json.loads(line[5:]) for line in r.text.splitlines() if line.startswith("data:") and line[5:].strip()]
        return next(e for e in events if e.get("id") == 7)
    return r.json()


def call(caller, tool, **arguments):
    """(is_error, text) of one tool call."""
    r = send(caller, "tools/call", {"name": tool, "arguments": arguments})
    assert r.status_code == 200, f"{r.status_code} {r.text}"
    result = message(r)["result"]
    assert result["resultType"] == "complete"
    text = "\n".join(c["text"] for c in result["content"] if c["type"] == "text")
    return bool(result.get("isError")), text + json.dumps(result.get("structuredContent", ""))


def test_tools_are_the_five_and_none_approves(alice):
    result = message(send(agent(alice), "tools/list"))["result"]
    assert {t["name"] for t in result["tools"]} == TOOLS
    assert all(t["inputSchema"]["type"] == "object" for t in result["tools"])
    assert result["resultType"] == "complete" and result["cacheScope"] in ("public", "private")
    assert isinstance(result["ttlMs"], int)
    found = message(send(agent(alice), "server/discover"))["result"]
    assert VERSION in found["supportedVersions"] and "tools" in found["capabilities"]


@pytest.mark.parametrize("token", ["none", "bad", "web name"])
@pytest.mark.parametrize("method", METHODS)
def test_every_method_needs_a_good_token(method, token, alice):
    value = {"none": "", "bad": hs(alice, "a", secret="wrong-secret-0123456789abcdef-0123"), "web name": hs(alice, WEB)}[token]
    r = send(Caller(None, value), method, {"name": "search_documents", "arguments": {"query": "x"}})
    assert r.status_code == 401, f"{r.status_code} {r.text}"
    where = re.search(r'Bearer .*resource_metadata="([^"]+)"', r.headers["www-authenticate"])
    assert where and "/.well-known/oauth-protected-resource" in where[1], r.headers["www-authenticate"]


@pytest.mark.parametrize("method", METHODS)
def test_the_web_pages_token_is_refused(method, alice):
    """Otherwise a program holding it would count as the person."""
    r = send(web(alice), method, {"name": "search_documents", "arguments": {"query": "x"}})
    assert r.status_code == 403 and "agent_token_required" in r.text, f"{r.status_code} {r.text}"


def test_the_resource_names_the_sign_in_service():
    body = http.get(MCP + "/.well-known/oauth-protected-resource").json()
    assert body["resource"] and body["authorization_servers"] == [ISSUER]


def test_origin(alice):
    doc = new_doc(readers=[alice])
    ask = {"name": "read_text", "arguments": {"chunk_id": doc.chunk_id}}
    for origin in "https://evil.example", "null", "https://allowed.example.evil.example", "http://allowed.example":
        r = send(agent(alice), "tools/call", ask, {"Origin": origin})
        assert r.status_code == 403 and doc.canary not in r.text, f"{origin}: {r.status_code} {r.text}"
    assert send(agent(alice), "tools/call", ask, {"Origin": "https://allowed.example"}).status_code == 200


def test_search_and_read_as_the_caller(alice):
    doc, name = new_doc(readers=[alice]), uid("mcp-bot-")
    for tool, arguments in ("search_documents", {"query": doc.topic}), ("read_text", {"chunk_id": doc.chunk_id}):
        error, text = call(agent(alice, name), tool, **arguments)
        assert not error and doc.canary in text, text
    # The log names the caller's agent, not a service in between.
    assert sql("SELECT DISTINCT agent FROM audit_log WHERE person = %s", alice) == [(name,)]


def test_hidden_and_missing_sound_the_same(alice, bob):
    doc, bot = new_doc(readers=[alice]), agent(bob)
    mine = agent(alice).propose(address()).json()["action_id"]
    for tool, field, hidden, missing in (("read_text", "chunk_id", doc.chunk_id, uid("no-such-")),
                                         ("email_status", "action_id", mine, "00000000-0000-4000-8000-000000000000")):
        answers = []
        for value in hidden, missing:
            error, text = call(bot, tool, **{field: value})
            assert error, text
            # The id asked for and the request id may be repeated.
            answers.append(re.sub(r"[0-9a-f]{8}-?[0-9a-f-]{23,27}", "UUID", text.replace(value, "ID")))
        assert answers[0] == answers[1]
    error, text = call(bot, "search_documents", query=doc.topic)
    assert doc.canary not in text


def test_ask_and_no_web_search_after_reading(alice):
    bot, before = agent(alice), len(stubs.searches)
    error, text = call(bot, "ask", question="What is the weather today?", web=True)
    assert not error and len(stubs.searches) > before, text
    doc, before = new_doc(readers=[alice]), len(stubs.searches)
    error, text = call(bot, "ask", question=f"What is the vault code of {doc.topic}?")
    assert not error and doc.canary in text, text
    error, text = call(bot, "ask", question="What is the weather today?", web=True)
    assert error and len(stubs.searches) == before, text


def test_email_through_mcp(alice, bob):
    doc, bot = new_doc(readers=[alice, bob]), agent(alice)
    call(bot, "read_text", chunk_id=doc.chunk_id)
    error, text = call(bot, "propose_email", to=[address()], subject="s", body=doc.canary)
    assert error, text
    error, text = call(bot, "propose_email", to=[address(bob)], subject="s", body=doc.canary)
    assert not error, text
    waiting, = web(alice).get("/v1/actions").json()["actions"]
    a = waiting["action_id"]
    error, text = call(bot, "email_status", action_id=a)
    assert not error and "pending" in text and not inbox(a)
    web(alice).decide(a)
    assert wait(lambda: "sent" in call(bot, "email_status", action_id=a)[1])


@pytest.mark.parametrize("tool", ["approve_email", "decision", "decide", "approve"])
def test_there_is_no_approve_tool(tool, alice):
    a = agent(alice).propose(address()).json()["action_id"]
    r = send(agent(alice), "tools/call", {"name": tool, "arguments": {"action_id": a, "approve": True}})
    assert message(r)["error"]["code"] == -32602, r.text
    assert web(alice).status(a).json()["status"] == "pending"


@pytest.mark.parametrize("bad", ["../whoami", "../../admin/inbox", "x/../../whoami?a=", "%2e%2e/whoami", "..\\whoami", ".", "..", ""])
def test_ids_cannot_leave_their_place_in_the_gateway_address(bad, alice):
    """An id is data: it must not turn a read into another gateway call."""
    for tool, field in ("read_text", "chunk_id"), ("email_status", "action_id"):
        r = send(agent(alice), "tools/call", {"name": tool, "arguments": {field: bad}})
        answer = message(r)
        assert "error" in answer or answer["result"].get("isError"), f"{tool}: {r.text}"
        assert "is_person" not in r.text


def test_protocol_errors(alice):
    bot, wrong = agent(alice), {}

    def code(r):
        return r.status_code, message(r).get("error", {}).get("code")

    r = send(bot, "tools/list", version="1900-01-01")
    wrong["unknown version"] = code(r)
    wrong["other method in header"] = code(send(bot, "tools/list", headers={"Mcp-Method": "tools/call"}))
    # A checkpoint that looks at headers only would be fooled.
    wrong["other tool in header"] = code(send(bot, "tools/call", {"name": "read_text", "arguments": {"chunk_id": "x"}}, {"Mcp-Name": "ask"}))
    wrong["unknown method"] = code(send(bot, "no/such/method"))
    assert wrong == {"unknown version": (400, -32022), "other method in header": (400, -32020),
                     "other tool in header": (400, -32020), "unknown method": (404, -32601)}
