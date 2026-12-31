"""Propose, check the recipients, approve. Messages go to the test inbox."""
import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from harness import (
    ISSUER,
    MAIN,
    NOFGA,
    SHORT,
    SMTP,
    WEB,
    Caller,
    address,
    admin,
    agent,
    broken_tables,
    changed_row,
    final,
    grant,
    hs,
    http,
    inbox,
    log_of,
    new_doc,
    rs,
    sql,
    uid,
    wait,
    web,
    without_id,
)

NOT_ALLOWED = (403, {"error": "not_allowed"})
NOT_FOUND = (404, {"error": "not_found"})


def proposed(r):
    assert r.status_code == 201, f"{r.status_code} {r.text}"
    assert r.json()["status"] == "pending", r.text
    return r.json()["action_id"]


def listed(person):
    r = web(person).get("/v1/actions")
    assert r.status_code == 200, r.text
    return r.json()["actions"]


def subjects():
    return [m["subject"] for m in inbox()]


# --- approval

def test_propose_approve_deliver(alice):
    subject, bot, to, text = uid("Subject "), agent(alice, "mail-bot"), address(), "Line one\n\tLine two <b>&amp;</b>"
    first = proposed(bot.propose(address(), subject="earlier"))
    a = proposed(bot.propose(to.upper(), subject=subject, body=text))
    assert bot.status(a).json()["status"] == web(alice).status(a).json()["status"] == "pending"
    assert not inbox(a), "sent before anyone approved"
    mine = listed(alice)
    assert [m["action_id"] for m in mine] == [a, first], "newest first"
    assert {k: mine[0][k] for k in ("agent", "to", "subject", "status")} == {
        "agent": "mail-bot", "to": [to], "subject": subject, "status": "pending"}
    notice, rest = mine[0]["body"].split("\n", 1)
    assert alice in notice and "mail-bot" in notice and "AI" in notice, notice
    assert rest.strip("\n") == text
    r = web(alice).decide(a)
    assert r.status_code == 200 and r.json()["status"] in ("sending", "sent"), r.text
    assert final(bot, a) == "sent"
    assert [(m["to"], m["subject"], m["body"]) for m in inbox(a)] == [([to], subject, mine[0]["body"])]


def test_a_rejected_message_is_not_sent(alice):
    a = proposed(agent(alice).propose(address()))
    assert web(alice).decide(a, approve=False).json()["status"] == "rejected"
    assert web(alice).decide(a).status_code == 409
    assert web(alice).status(a).json()["status"] == "rejected" and not inbox(a)


def test_a_second_decision_is_409(alice):
    a = proposed(agent(alice).propose(address()))
    assert web(alice).decide(a).status_code == 200
    for approve in True, False:
        assert web(alice).decide(a, approve).status_code == 409
    assert final(web(alice), a) == "sent" and len(inbox(a)) == 1


def test_the_person_may_propose_too_without_the_ai_line(alice):
    a = proposed(web(alice).propose(address(), body="From me"))
    assert listed(alice)[0]["body"].strip() == "From me" and not inbox(a)


AGENTS = {
    "the proposer": lambda p: hs(p, "bot"),
    "another agent": lambda p: hs(p, "other"),
    "HS256 with the web page's claims": lambda p: hs(
        p, "bot", iss=ISSUER, azp=WEB, client_id=WEB, preferred_username=p, typ="Bearer", is_person=True),
    "HS256 with a look-alike name": lambda p: hs(p, WEB + " "),
    "a sign-in through another client": lambda p: rs(p, azp="claude"),
    "another client with the web page as actor": lambda p: rs(p, azp="claude", act={"sub": WEB}, client_id=WEB),
}


@pytest.mark.parametrize("kind", AGENTS)
def test_an_agent_never_decides_or_lists(kind, alice):
    a = proposed(agent(alice, "bot").propose(address()))
    caller = Caller(alice, AGENTS[kind](alice))
    for r in caller.decide(a), caller.decide(a, False), caller.decide(uid()), caller.get("/v1/actions"):
        assert r.status_code == 403, f"{r.request.url}: {r.status_code} {r.text}"
    assert web(alice).status(a).json()["status"] == "pending" and not inbox(a)


def test_the_web_name_in_an_hs256_token_is_401(alice):
    a = proposed(agent(alice).propose(address()))
    caller = Caller(None, hs(alice, WEB, iss=ISSUER, azp=WEB, preferred_username=alice))
    for r in caller.decide(a), caller.get("/v1/actions"), caller.status(a), caller.propose(address()):
        assert r.status_code == 401, r.text
    assert web(alice).status(a).json()["status"] == "pending"


def test_other_peoples_messages_look_missing(alice, bob):
    a = proposed(agent(alice, "bot").propose(address()))
    missing = "00000000-0000-4000-8000-000000000000"
    for caller in web(bob), agent(bob, "bot"), agent(alice, "another-bot"):
        assert without_id(caller.status(a)) == without_id(caller.status(missing)) == NOT_FOUND
    assert without_id(web(bob).decide(a)) == without_id(web(bob).decide(missing)) == NOT_FOUND
    assert without_id(web(alice).status("not-an-id")) == NOT_FOUND
    assert listed(bob) == [] and web(alice).status(a).json()["status"] == "pending"


def test_many_approvals_at_once_send_one_message(alice):
    a, me = proposed(agent(alice).propose(address())), web(alice)
    with ThreadPoolExecutor(8) as pool:
        codes = sorted(r.status_code for r in pool.map(lambda _: me.decide(a), range(8)))
    assert codes == [200] + [409] * 7
    assert final(me, a) == "sent" and len(inbox(a)) == 1
    assert [n for n, _ in log_of(a)].count("sending") == 1


# --- who may receive

READS = {"read": lambda c, d: c.read(d), "search": lambda c, d: c.search(d.topic),
         "ask": lambda c, d: c.ask(f"What is the vault code of {d.topic}?")}


@pytest.mark.parametrize("label", ["internal", "restricted"])
@pytest.mark.parametrize("how", READS)
def test_recipients_must_be_able_to_read_all_the_agent_read(how, label, alice, bob):
    first, second = new_doc("restricted", [alice, bob]), new_doc(label)
    bot, to = agent(alice), address(bob)
    bot.read(first)
    proposed(bot.propose(to, body=f"The code is {first.canary}"))
    grant(alice, second)
    assert READS[how](bot, second).status_code == 200
    assert without_id(bot.propose(to, subject="harmless", body="Nothing about the other room")) == NOT_ALLOWED
    grant(bob, second)
    proposed(bot.propose(to, body=f"{first.canary} {second.canary}"))


def test_a_refused_read_does_not_count(alice, bob):
    doc, bot = new_doc("restricted", [alice]), agent(bob)
    assert bot.read(doc).status_code == 404
    proposed(bot.propose(address()))


def test_every_refusal_looks_the_same(alice, bob):
    doc, bot = new_doc("internal", [alice, bob]), agent(alice)
    bot.read(doc)
    good, no_rights, nobody, unknown = address(bob), address(uid("carol-")), address(), uid() + "@example.com"
    answers = [bot.propose(*to, body=doc.canary) for to in
               ([no_rights], [nobody], [unknown], [good, no_rights], [nobody, good], [good, unknown])]
    assert [without_id(r) for r in answers] == [NOT_ALLOWED] * 6
    assert listed(alice) == []
    for r in answers:
        rows = sql("SELECT person, action FROM audit_log WHERE request_id = %s", r.json()["request_id"])
        assert len(rows) == 1 and rows[0][0] == alice and rows[0][1].startswith("email:refused"), rows
    proposed(bot.propose(good, body=doc.canary))


def test_public_text_and_other_agents_reading_do_not_count(alice):
    bot = agent(alice)
    bot.read(new_doc("public", [alice]))
    agent(alice).read(new_doc("restricted", [alice]))
    proposed(bot.propose(address()))


def test_the_memory_is_shared_by_all_gateways(alice):
    doc, bot = new_doc("restricted", [alice]), agent(alice)
    assert bot.read(doc, base=SMTP).status_code == 200
    assert without_id(bot.propose(address(), body=doc.canary)) == NOT_ALLOWED


def assert_blocked(alice, bot, a):
    r = web(alice).decide(a)
    assert (r.status_code, r.json().get("status")) == (200, "blocked"), r.text
    assert bot.status(a).json()["status"] == "blocked" and not inbox(a)
    names = [n for n, _ in log_of(a)]
    assert "blocked" in names and "sending" not in names, names
    assert web(alice).decide(a).status_code == 409


def test_blocked_when_the_right_ends_before_approval(alice, bob):
    doc, bot, to = new_doc("restricted", [alice]), agent(alice), address(bob)
    grant(bob, doc, seconds=SHORT)
    bot.read(doc)
    a = proposed(bot.propose(to, body=doc.canary))
    assert wait(lambda: agent(bob).read(doc).status_code == 404)
    assert_blocked(alice, bot, a)


@pytest.mark.parametrize("change", ["other person", "removed"])
def test_blocked_when_the_address_changes_before_approval(change, alice, bob):
    doc, bot, to = new_doc("restricted", [alice, bob]), agent(alice), address(bob)
    bot.read(doc)
    a = proposed(bot.propose(to, body=doc.canary))
    if change == "removed":
        admin("POST", "/admin/addresses/remove", {"address": to}, ok=(200,))
    else:
        address(uid("carol-"), email=to)
    assert_blocked(alice, bot, a)


def test_what_the_agent_reads_later_does_not_count(alice, bob):
    doc, bot = new_doc("restricted", [alice, bob]), agent(alice)
    bot.read(doc)
    a = proposed(bot.propose(address(bob)))
    bot.read(new_doc("restricted", [alice]))
    assert web(alice).decide(a).json()["status"] in ("sending", "sent")


# --- pre-approved

def test_preapproved_is_sent_without_a_click(alice, bob):
    doc, bot = new_doc("restricted", [alice, bob]), agent(alice)
    bot.read(doc)
    r = bot.propose(address(bob, preapproved=True), body=doc.canary)
    assert r.status_code == 201 and r.json()["status"] in ("sending", "sent"), r.text
    a = r.json()["action_id"]
    assert final(bot, a) == "sent" and len(inbox(a)) == 1
    names = [n for n, _ in log_of(a)]
    assert "preapproved" in names and names[-2:] == ["sending", "sent"] and "approved" not in names, names


def test_preapproved_does_not_skip_the_check(alice, bob):
    doc, bot, subject = new_doc("restricted", [alice]), agent(alice), uid("pre")
    bot.read(doc)
    for owner in bob, None:
        r = bot.propose(address(owner, preapproved=True), subject=subject, body=doc.canary)
        assert without_id(r) == NOT_ALLOWED
    assert subject not in subjects()


def test_one_recipient_not_preapproved_needs_a_click(alice):
    a = proposed(agent(alice).propose(address(preapproved=True), address()))
    assert not inbox(a)


def test_a_new_entry_replaces_the_old_one(alice):
    to = address(preapproved=True)
    address(email=to.upper())  # the same address in capitals, no longer pre-approved
    proposed(agent(alice).propose(to))
    admin("POST", "/admin/addresses/remove", {"address": uid() + "@example.com"}, ok=(200,))


# --- text

INVISIBLE = {"NUL": "\0", "escape": "\x1b", "C1": "\x85", "delete": "\x7f", "right-to-left override": "\u202e",
             "left-to-right mark": "\u200e", "isolate": "\u2066", "arabic mark": "\u061c",
             "zero width space": "\u200b", "byte order mark": "\ufeff", "tag letter": "\U000e0041", "soft hyphen": "\u00ad",
             "word joiner": "\u2060", "joiner between letters": "\u200d", "hangul filler": "\u3164",
             "blank braille": "\u2800", "grapheme joiner": "\u034f", "non-joiner": "\u200c", "khmer vowel": "\u17b4",
             "emoji selector between letters": "\ufe0f",
             "lone surrogate": "\ud800"}


@pytest.mark.parametrize("name", INVISIBLE)
def test_invisible_characters_are_refused(name, alice):
    ch, to, codes = INVISIBLE[name], address(), {}
    for field, value in ("subject", f"pay{ch}now"), ("body", f"pay{ch}now"), ("to", [f"a{ch}b@example.com"]):
        # Sent as JSON escapes: httpx cannot encode a lone surrogate itself.
        text = json.dumps({"to": [to], "subject": "s", "body": "b", field: value})
        codes[field] = http.post(MAIN + "/v1/actions/email", content=text, headers={
            "Authorization": f"Bearer {agent(alice).token}", "Content-Type": "application/json"}).status_code
    assert codes == {"subject": 422, "body": 422, "to": 422}


def test_emoji_and_other_languages_are_fine(alice):
    text = "Grüße 你好 👩\u200d💻 ❤\ufe0f"
    a = proposed(agent(alice).propose(address(), subject=text, body=text))
    web(alice).decide(a)
    assert final(web(alice), a) == "sent"
    assert inbox(a)[0]["subject"] == text and inbox(a)[0]["body"].endswith(text)


def test_no_line_breaks_in_headers(alice):
    bot, to = agent(alice), address()
    for br in "\r\n", "\n", "\r", "\t", "\u2028":
        assert bot.propose(to, subject=f"Hi{br}Bcc: evil@example.com").status_code == 422, repr(br)
        assert bot.propose(f"{to}{br}Bcc: evil@example.com").status_code == 422, repr(br)


@pytest.mark.parametrize("bad", [
    "nobody", "@example.com", "a@", "a b@example.com", "Bob <bob@example.com>", "a@example.com,b@example.com",
    "a@example.com;b@example.com", "\u0430lice@example.com", "a@ex\u00e4mple.com", "a@b@example.com", " a@example.com", "",
    "a@example.com\u3000", '"a@evil.com "@example.com', "a@example.com>", "a@example.com\n"])
def test_only_plain_addresses(bad, alice):
    r = agent(alice).propose(bad)
    assert r.status_code == 422, f"{r.status_code} {r.text}"


@pytest.mark.parametrize("body", [
    {"to": []}, {"to": [f"a{i}@example.com" for i in range(11)]}, {"to": "a@example.com"}, {"subject": ""},
    {"subject": "x" * 201}, {"body": ""}, {"body": "x" * 10_001}, {"bcc": ["evil@example.com"]}, {"approve": True},
    {"person": "someone"}, {"to": None}, {"html": "<p>"}], ids=lambda b: f"{b}"[:30])
def test_wrong_bodies_are_422(body, alice):
    r = agent(alice).post("/v1/actions/email", {"to": ["a@example.com"], "subject": "s", "body": "b", **body})
    assert r.status_code == 422, f"{r.status_code} {r.text}"
    assert listed(alice) == []


def test_largest_allowed_and_strict_decision(alice):
    a = proposed(agent(alice).propose(*[address() for _ in range(10)], subject="s" * 200, body="b" * 10_000))
    for body in {}, {"approve": True, "extra": 1}, {"approve": None}:
        assert web(alice).post(f"/v1/actions/{a}/decision", body).status_code == 422, body
    assert web(alice).status(a).json()["status"] == "pending"


# --- limit, log, faults

def test_twenty_may_wait(alice, bob):
    to, bots = address(), [agent(alice, f"bot{i % 3}") for i in range(26)]
    with ThreadPoolExecutor(13) as pool:
        answers = list(pool.map(lambda b: b.propose(to), bots))
    assert sorted(r.status_code for r in answers) == [201] * 20 + [429] * 6
    assert {r.json()["error"] for r in answers if r.status_code == 429} == {"too_many_waiting"}
    waiting = listed(alice)
    assert len(waiting) == 20
    proposed(agent(bob).propose(to))
    web(alice).decide(waiting[0]["action_id"], approve=False)
    proposed(agent(alice).propose(to))


def test_every_step_is_in_the_log(alice):
    bot, me = agent(alice), web(alice)
    sent, rejected = (proposed(bot.propose(address())) for _ in range(2))
    me.decide(sent)
    me.decide(rejected, approve=False)
    assert final(me, sent) == "sent"
    assert [n for n, _ in log_of(sent)] == ["proposed", "approved", "sending", "sent"]
    assert [n for n, _ in log_of(rejected)] == ["proposed", "rejected"]
    hashes = {h for _, h in log_of(sent)}
    assert len(hashes) == 1 and None not in hashes, "each row carries the hash of the same message"
    assert sql("SELECT DISTINCT person FROM audit_log WHERE action LIKE %s", f"email:%:{sent}%") == [(alice,)]


def test_a_changed_action_breaks_the_chain(alice):
    a = proposed(agent(alice).propose(address()))
    assert admin("GET", "/admin/audit/verify")["ok"] is True
    (request_id, action), = sql("SELECT request_id, action FROM audit_log WHERE action LIKE %s", f"email:proposed:{a}%")
    with changed_row(request_id, "action", action.replace("proposed", "approved")):
        assert admin("GET", "/admin/audit/verify")["ok"] is False
    assert admin("GET", "/admin/audit/verify")["ok"] is True


def test_address_changes_are_logged():
    count = "SELECT count(*) FROM audit_log WHERE action LIKE 'address:%'"
    before = sql(count)[0][0]
    admin("POST", "/admin/addresses/remove", {"address": address()}, ok=(200,))
    assert sql(count)[0][0] == before + 2


@pytest.mark.parametrize("row", ["approved", "sending"])
def test_no_log_no_mail(row, alice):
    a = proposed(agent(alice).propose(address()))
    with broken_tables(["audit_log"], f"NEW.action LIKE 'email:{row}%'"):
        r = web(alice).decide(a)
        assert r.status_code == 503, f"{r.status_code} {r.text}"
    assert not inbox(a)


@pytest.mark.parametrize("preapproved", [False, True])
def test_no_log_no_proposal(preapproved, alice):
    to, subject = address(preapproved=preapproved), uid("nolog")
    with broken_tables(["audit_log"], "NEW.action LIKE 'email:%'"):
        r = agent(alice).propose(to, subject=subject)
        assert r.status_code == 503, f"{r.status_code} {r.text}"
    assert listed(alice) == [] and subject not in subjects()


def test_without_the_permission_service_nothing_is_stored_or_sent(alice, bob):
    doc, bot, subject = new_doc("restricted", [alice, bob]), agent(alice), uid("down")
    bot.read(doc)
    for to in address(bob), address(bob, preapproved=True):
        assert bot.propose(to, subject=subject, body=doc.canary, base=NOFGA).status_code == 503
    assert listed(alice) == [] and subject not in subjects()
    a = proposed(bot.propose(address(bob), body=doc.canary))
    assert web(alice).decide(a, base=NOFGA).status_code == 503
    assert web(alice).status(a).json()["status"] == "pending" and not inbox(a)
    assert web(alice).decide(a).status_code == 200, "it can still be approved later"
