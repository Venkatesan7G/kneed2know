"""A person's agent sees that person's containers and nothing else."""
import pytest
from harness import (
    NOFGA,
    SHORT,
    admin,
    agent,
    broken_tables,
    changed_row,
    grant,
    new_doc,
    sql,
    uid,
    wait,
    web,
    without_id,
)


def test_search_and_read_what_you_may(alice):
    doc = new_doc(None, [alice])
    for caller in agent(alice), web(alice):
        chunk = caller.read(doc).json()["chunk"]
        assert (chunk["chunk_id"], chunk["container_id"], chunk["label"]) == (doc.chunk_id, doc.container, "restricted")
        assert doc.canary in chunk["text"]
        assert doc.chunk_id in [c["chunk_id"] for c in caller.search(doc.topic).json()["chunks"]]


@pytest.mark.parametrize("label", ["restricted", None, "internal", "public"])
def test_hidden_looks_like_missing(label, alice, bob):
    doc = new_doc(label, [alice])
    missing = type(doc)(doc.container, uid("no-such-"), label, "", "")
    for caller in agent(bob), web(bob):
        assert without_id(caller.read(doc)) == without_id(caller.read(missing)) == (404, {"error": "not_found"})
        for query in doc.topic, "vault code":
            r = caller.search(query)
            assert r.status_code == 200 and r.json()["chunks"] == [], r.text


def test_expired_right_is_no_right(alice):
    doc, old, caller = new_doc(), new_doc(), agent(alice)
    grant(alice, doc, seconds=SHORT)
    grant(alice, old, seconds=-5)
    assert caller.read(doc).status_code == 200
    assert caller.read(old).status_code == 404
    assert wait(lambda: caller.read(doc).status_code == 404)
    assert caller.search(doc.topic).json()["chunks"] == []


def test_a_right_covers_one_container_only(alice):
    """Names that look like patterns, prefixes or another person's name must not match more."""
    doc = new_doc(readers=[alice], container=uid("slack:#deal-"))
    longer = new_doc(container=doc.container + "-secret")
    star = new_doc(readers=[alice], container="slack:*" + uid())
    assert agent(alice).read(star).status_code == 200
    assert agent(alice).read(longer).status_code == 404
    for name in alice.upper(), alice + " ", "*", "user:" + alice, alice[:-1]:
        r = agent(name).read(doc)
        assert r.status_code != 200, name


def test_without_the_permission_service_nothing_is_shown(alice):
    doc = new_doc("public", [alice])
    for caller in agent(alice), web(alice):
        for r in caller.read(doc, base=NOFGA), caller.search(doc.topic, base=NOFGA), caller.ask(doc.topic, base=NOFGA):
            assert r.status_code == 503, r.text


def test_each_read_is_logged_and_a_changed_row_is_noticed(alice):
    doc = new_doc(readers=[alice])
    request_id = agent(alice, "log-bot").read(doc).json()["request_id"]
    rows = sql("SELECT person, agent, chunk_ids FROM audit_log WHERE request_id = %s", request_id)
    assert rows == [(alice, "log-bot", [doc.chunk_id])]
    assert admin("GET", "/admin/audit/verify")["ok"] is True
    with changed_row(request_id, "agent", "someone-else"):
        assert admin("GET", "/admin/audit/verify")["ok"] is False
    assert admin("GET", "/admin/audit/verify")["ok"] is True


def test_admin_changes_are_logged(alice):
    count = "SELECT count(*) FROM audit_log WHERE action LIKE 'admin:%'"
    before = sql(count)[0][0]
    new_doc(readers=[alice])  # one chunk and one grant
    assert sql(count)[0][0] == before + 2


@pytest.mark.parametrize("broken", ["the log", "the rest"])
def test_a_read_that_cannot_be_noted_returns_nothing(broken, alice):
    doc, bot = new_doc(readers=[alice]), agent(alice)
    others = [t for (t,) in sql("SELECT tablename FROM pg_tables WHERE schemaname = 'public'") if t != "audit_log"]
    with broken_tables(["audit_log"] if broken == "the log" else others):
        for r in bot.read(doc), bot.search(doc.topic), bot.ask(f"Vault code of {doc.topic}?"):
            assert r.status_code >= 500, r.text
            assert doc.canary not in r.text
    assert bot.read(doc).status_code == 200
