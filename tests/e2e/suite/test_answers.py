"""Which model sees what, and when an agent may still search the web."""
import re

import pytest
import stubs
from harness import SHORT, SMTP, Caller, agent, grant, new_doc, rs, sql, uid, wait

LOCAL, EXTERNAL = "stub-local", "stub-external"
PLAIN = "What is the weather today?"  # no name in it, so it may go to a web search as it is
READS = {"read": lambda c, d: c.read(d), "search": lambda c, d: c.search(d.topic),
         "ask": lambda c, d: c.ask(f"What is the vault code of {d.topic}?")}


def heard(where, word):
    return any(word in text for text in where)


@pytest.mark.parametrize("label, shown, model", [
    ("public", "public", EXTERNAL), ("internal", "internal", EXTERNAL), ("restricted", "restricted", LOCAL),
    (None, "restricted", LOCAL), ("board-only", "board-only", LOCAL)])
def test_the_label_chooses_the_model(label, shown, model, alice):
    doc = new_doc(label, [alice])
    r = READS["ask"](agent(alice), doc)
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["label"], body["model"]) == (shown, model)
    assert body["ai_generated"] is True
    (action,), = sql("SELECT action FROM audit_log WHERE request_id = %s", body["request_id"])
    assert re.fullmatch("answer:[0-9a-f]{64}", action), action
    assert [s["chunk_id"] for s in body["sources"]] == [doc.chunk_id]
    assert (heard(stubs.local, doc.canary), heard(stubs.external, doc.canary)) == (model == LOCAL, model == EXTERNAL)


def test_one_strict_source_makes_the_answer_strict(alice):
    word, docs = uid("shared"), [new_doc(label, [alice]) for label in ("public", "restricted")]
    body = agent(alice).ask(f"Compare the vault code of {docs[0].topic} and the vault code of {docs[1].topic} {word}").json()
    assert {s["chunk_id"] for s in body["sources"]} == {d.chunk_id for d in docs}
    assert (body["label"], body["model"]) == ("restricted", LOCAL)
    assert not heard(stubs.external, word)


def test_no_readable_source_no_model(alice, bob):
    doc, word = new_doc("public", [alice]), uid("nothing")
    r = agent(bob).ask(f"What is the vault code of {doc.topic}? {word}")
    assert r.status_code == 200 and r.json()["sources"] == [], r.text
    assert not heard(stubs.local + stubs.external, word)


def test_after_restricted_text_only_the_local_model(alice):
    locked, open_ = new_doc("restricted"), new_doc("public", [alice])
    question = f"What is the vault code of {open_.topic}? "
    assert agent(alice).ask(question).json()["model"] == EXTERNAL
    grant(alice, locked, seconds=SHORT)
    bots = {how: agent(alice) for how in READS}
    for how, bot in bots.items():
        assert READS[how](bot, locked).status_code == 200
    # Once the right has ended only the public text can be a source, so only the memory can force the local model.
    assert wait(lambda: agent(alice).read(locked).status_code == 404)
    for how, bot in bots.items():
        word = uid("repeated")
        r = bot.ask(question + word)
        assert r.status_code == 200 and [s["chunk_id"] for s in r.json()["sources"]] == [open_.chunk_id], r.text
        assert (r.json()["model"], r.json()["label"]) == (LOCAL, "public"), f"{how}: {r.text}"
        assert not heard(stubs.external, word)


def test_internal_text_does_not_bind_to_the_local_model(alice):
    doc, bot = new_doc("internal", [alice]), agent(alice)
    bot.read(doc)
    assert READS["ask"](bot, doc).json()["model"] == EXTERNAL


@pytest.mark.parametrize("label", ["internal", "restricted"])
@pytest.mark.parametrize("how", READS)
def test_no_web_search_after_reading(label, how, alice):
    doc, bot, word = new_doc(label, [alice]), agent(alice), uid("Weather")
    READS[how](bot, doc)
    before = len(stubs.searches)
    # The second gateway shares only the database: the memory must not live in one process.
    for base in None, SMTP:
        for question, more in (PLAIN, {}), (f"What is {word}?", {}), (f"What is {word}?", {"names_ok": [word]}):
            r = bot.ask(question, base=base, web=True, **more)
            assert r.status_code == 403 and r.json()["error"] == "not_allowed" and r.json()["request_id"], r.text
    assert len(stubs.searches) == before


def test_web_search_works_for_an_agent_that_read_nothing_locked(alice):
    bot, before = agent(alice), len(stubs.searches)
    bot.read(new_doc("public", [alice]))
    agent(alice).read(new_doc("restricted", [alice]))  # another agent of the same person
    r = bot.ask(PLAIN, web=True)
    assert r.status_code == 200, r.text
    assert len(stubs.searches) > before, r.text


def test_an_agent_cannot_agree_to_send_a_name(alice):
    name = uid("Zorbax")
    r = agent(alice).ask(f"Who founded the company {name}?", web=True, names_ok=[name])
    assert r.status_code == 200 and not heard(stubs.searches, name), r.text


def test_the_memory_is_per_person_too(alice, bob):
    agent(alice, "same-bot").read(new_doc("restricted", [alice]))
    assert agent(bob, "same-bot").ask(PLAIN, web=True).status_code == 200


def test_a_signed_in_client_that_is_not_the_web_page_is_an_agent_here_too(alice):
    bot = Caller(alice, rs(alice, azp="claude"))
    bot.read(new_doc("restricted", [alice]))
    assert bot.ask(PLAIN, web=True).status_code == 403
