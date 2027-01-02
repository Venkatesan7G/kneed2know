"""The same answer path with the internet on and off, and what the outside audit of 2 January 2027 found."""
import time

import pytest
from fastapi.testclient import TestClient

from need2know import app, auth, fetch, models, web
from need2know.auth import Caller
from need2know.keycloak import Keycloak

PAGE = {"url": "https://example.org", "title": "t", "snippet": "public fact"}
ROOM = {"chunk_id": "h", "doc_id": "hotels", "container_id": "x", "label": "internal", "text": "The expense limit for hotels is 150 EUR. Breakfast is not included."}


@pytest.fixture
def both(monkeypatch):
    """One document, one web page, and a local model that says what `say` and `verdict` hold."""
    seen: dict = {"sent": [], "asked": [], "say": "150 EUR.", "web": "Usually 120 EUR.", "verdict": "FACT", "trace": {}}
    monkeypatch.setattr(app, "is_person", lambda who: True)
    monkeypatch.setattr(app.store, "save_trace", lambda data: seen.update(trace=data))
    for name in ("record", "note_attempt", "note_reads"):
        monkeypatch.setattr(app.store, name, lambda *a, **k: None)
    monkeypatch.setattr(app.store, "rows", lambda *a: [])
    monkeypatch.setattr(app.store, "recent", lambda *a: [])
    monkeypatch.setattr(app.store, "search", lambda *a: [ROOM])
    monkeypatch.setattr(app.store, "pieces", lambda *a: [ROOM])
    monkeypatch.setattr(app.permissions, "containers", lambda person: ["x"])
    monkeypatch.setattr(app.embed, "query", lambda text: "[0]")
    monkeypatch.setattr(app.embed, "scores", lambda q, texts: [1.0] * len(texts))
    monkeypatch.setattr(web.fetch, "read_all", lambda urls: {})
    monkeypatch.setattr(web, "search_all", lambda queries: seen["sent"].extend(queries) or [PAGE])
    monkeypatch.setattr(models, "route", lambda label: models.Model("u", "external" if label in ("public", "internal") else "local"))
    monkeypatch.setattr(models, "where", lambda m, env=None: m.name)
    monkeypatch.setattr(models, "understand", lambda m, q, earlier: seen.get("lines", q))
    monkeypatch.setattr(models, "searches", lambda m, part, message, earlier: [part])
    monkeypatch.setattr(models, "suggest", lambda *a: [])
    monkeypatch.setattr(models, "ask", lambda m, q, s: seen["asked"].append(m.name) or seen["web" if "public fact" in str(s) else "say"])
    monkeypatch.setattr(models, "_chat", lambda m, system, user, *a: seen["verdict"] if "150" in user or "included" in user or "free" in user.lower() else "FACT")
    return seen


def put(question, **more):
    return app.answer(app.Question(question=question, **more), Caller("anna", "web"))


@pytest.mark.parametrize("on", [True, False])
def test_an_answer_from_the_documents_is_the_same_with_the_internet_on(both, on):
    both["say"] = "The limit is 150 EUR. Breakfast is not included."
    out = put("What is the limit for hotels?", web=on)
    assert out["answer"] == both["say"] and not both["sent"] and out["sources"][0]["doc_id"] == "hotels"


def test_what_the_documents_leave_open_is_added_and_not_replaced(both):
    both.update(say="150 EUR. What breakfast costs is not recorded.", verdict="BOTH")
    assert put("How much is a hotel room with breakfast?", web=True)["answer"] == f"{both['say']}\n\nWith web results: Usually 120 EUR."


@pytest.mark.parametrize("say, verdict, kept", [
    ("No free parking is available at the Hamburg office.", "FACT", True),  # a true no is an answer
    ("None of the documents mention free parking.", "NOTHING", False), ("Das steht nicht in den Unterlagen. 150", "NOTHING", False)])
def test_the_model_says_what_its_reply_was(both, say, verdict, kept):
    both.update(say=say, verdict=verdict)
    assert put("Is there parking at the office?")["answer"] == (say if kept else app.NO_ACCESS)


def test_without_a_verdict_the_patterns_decide(monkeypatch):
    def down(*a, **k):
        raise models.Unavailable("down")
    monkeypatch.setattr(models, "_chat", down)
    assert models.judged(models.Model("u", "m"), "q", "There is no information about that.", []) == ""
    assert models.judged(models.Model("u", "m"), "q", "30 days.", []) == "30 days."


def test_a_question_about_the_company_is_searched_only_with_the_words_the_person_saw(both):
    both.update(say="NO_ANSWER", verdict="NOTHING")
    asked = "Can we deduct a home office?"
    out = put(asked, web=True)
    assert out["answer"] == app.ASK_WORDS and not both["sent"] and out["confirm"]["searches"] == out["confirm"]["names"]
    put(asked, web=True, names_ok=["something else"])
    assert not both["sent"]
    assert put(asked, web=True, names_ok=out["confirm"]["names"])["answer"].startswith("With web results") and both["sent"] == out["confirm"]["searches"]


def test_an_agent_cannot_agree_for_the_person(both, monkeypatch):
    both.update(say="NO_ANSWER", verdict="NOTHING")
    monkeypatch.setattr(app, "is_person", lambda who: False)
    monkeypatch.setattr(app.store, "reads", lambda *a: [])
    assert "confirm" not in put("Can we deduct a home office?", web=True) and not both["sent"]


def test_a_dead_search_engine_or_external_model_costs_no_answer(both, monkeypatch):
    def down(*a):
        raise models.Unavailable("down")
    monkeypatch.setattr(web, "search_all", down)
    both["lines"] = "What is the limit for hotels?\nWhat does a train ticket cost?"
    monkeypatch.setattr(models, "judged", lambda m, q, reply, s: models.Found() if "train" in q else models.Found(reply))
    assert "150 EUR." in put("limit for hotels, and what does a train ticket cost", web=True)["answer"]
    monkeypatch.setattr(models, "ask", lambda m, q, s: down() if m.name == "external" else "150 EUR.")
    out = put("What is the limit for hotels?")
    assert out["answer"] == "150 EUR." and out["model"] == "local"


def test_hello_is_not_a_search(both):
    both["lines"] = "CHAT"
    out = put("hey, thanks!")
    assert out["answer"] == app.SMALL_TALK and out["sources"] == [] and not both["asked"]


def test_a_page_that_never_ends_is_left(monkeypatch):
    class Drip:
        is_redirect, headers, charset_encoding = False, {"content-type": "text/html"}, "utf-8"
        def __enter__(self): return self
        def __exit__(self, *a): return None
        def raise_for_status(self): return None
        def iter_bytes(self):
            while True:
                clock[0] += 1
                yield b"x"
    clock = [0.0]
    monkeypatch.setattr(fetch, "public_address", lambda host: "93.184.216.34")
    monkeypatch.setattr(fetch.httpx.Client, "stream", lambda *a, **k: Drip())
    monkeypatch.setattr(fetch, "time", type("T", (), {"monotonic": staticmethod(lambda: clock[0])}))
    start = time.monotonic()
    assert len(fetch.get("https://example.org/")) < 10 and time.monotonic() - start < 1


@pytest.fixture
def admin(monkeypatch):
    """The admin pages with Keycloak, OpenFGA and the database replaced by a list of what was done."""
    did: list = []
    monkeypatch.setattr(auth, "WEB_CLIENT", "web")
    monkeypatch.setattr(app.store, "rows", lambda sql, *a: [{"name": "board", "container": "src:board", "audience": "privileged", "label": "restricted"}] if "FROM sources" in sql else [])
    monkeypatch.setattr(app.store, "run", lambda sql, p=(): did.append((" ".join(sql.split()[:3]), *p)))
    monkeypatch.setattr(app.store, "record", lambda *a, **k: did.append(("log", a[4])))
    monkeypatch.setattr(app.permissions, "containers", lambda person: ["slack:#deal-orion"])
    monkeypatch.setattr(app.permissions, "ends", lambda person: {})
    monkeypatch.setattr(app.permissions, "revoke", lambda p, c: did.append(("revoke", p, c)))
    monkeypatch.setattr(app.permissions, "grant", lambda p, c, until: did.append(("grant", p, c)))
    monkeypatch.setattr(Keycloak, "find", lambda self, name: {"id": "7", "username": name, "roles": ["privileged"]})
    monkeypatch.setattr(Keycloak, "create", lambda self, *a: did.append(("create", a[0])))
    monkeypatch.setattr(Keycloak, "set_roles", lambda self, user, roles: did.append(("roles", *sorted(roles))))
    monkeypatch.setattr(Keycloak, "delete", lambda self, user: did.append(("delete", user["username"])))
    app.app.dependency_overrides[app.identify] = lambda: (Caller("root", "web"), frozenset({"admin"}))
    yield TestClient(app.app), did
    app.app.dependency_overrides.clear()


def test_a_right_is_taken_away_before_the_role_and_logged_before_both(admin):
    http, did = admin
    assert http.put("/ui/admin/users/eva/roles", json={"roles": []}).status_code == 200
    kinds = [d[0] for d in did]
    assert kinds.index("log") < kinds.index("revoke") < kinds.index("roles") and "grant" not in kinds


def test_a_new_person_with_an_old_name_inherits_nothing(admin):
    http, did = admin
    assert http.delete("/ui/admin/users/eva").status_code == 200
    left = [("revoke", "eva", "slack:#deal-orion"), ("revoke", "eva", "src:board"), ("DELETE FROM actions", "eva"), ("DELETE FROM reads", "eva")]
    assert all(x in did for x in left) and did[-1] == ("delete", "eva")
    did.clear()
    assert http.post("/ui/admin/users", json={"username": "eva", "password": "a-long-password-1", "roles": [], "sources": []}).status_code == 201
    assert all(x in did for x in left)


def test_only_an_admin_sees_what_others_asked(monkeypatch):
    asked: list = []
    monkeypatch.setattr(auth, "WEB_CLIENT", "web")
    monkeypatch.setattr(app.store, "record", lambda *a, **k: None)
    monkeypatch.setattr(app.store, "rows", lambda sql, params=(): asked.append(params) or [])
    try:
        for roles, whose in (({"privileged"}, "lena"), ({"admin"}, None)):
            app.app.dependency_overrides[app.identify] = lambda roles=roles: (Caller("lena", "web"), frozenset(roles))
            asked.clear()
            assert TestClient(app.app).get("/ui/traces").status_code == 200
            assert {"p": whose} in asked
            assert TestClient(app.app).get("/ui/traces/1/runs").status_code == 200 and (1, whose, whose, whose) in asked
    finally:
        app.app.dependency_overrides.clear()


def test_sums_are_worked_out_by_code():
    done = models.worked_out
    assert done("Nordwind pays [[240,000 - 240,000 * 12%]] EUR.") == "Nordwind pays 211,200 EUR."
    assert done("[[61 - 44]] people, [[2 * 184 * 0.30]] EUR, [[10 / 4]] days") == "17 people, 110.4 EUR, 2.5 days"
    for other in ("[[Nordwind]]", "[[1 / 0]]", "[[9 ** 9 ** 9]]", "[[__import__('os')]]", "[[(1]]"):
        assert done(other) == other.strip("[]"), other


def test_one_unheard_name_does_not_sink_the_other_question(both):
    both["lines"] = "What is the limit for hotels, and what is the Halvorsen contract worth?"
    out = put("what is the limit for hotels, and what is the Halvorsen contract worth")["answer"]
    assert "150 EUR." in out and app.NO_PART in out


def test_remarks_nobody_asked_for_are_cut(both):
    both["say"] = "Everyone has 30 days free, but they do not specify a country."
    assert put("How many days off?")["answer"] == "Everyone has 30 days free."


def test_two_questions_on_one_line_are_two():
    _, needs = app.librarian.read_needs("How many vacation days do I have? What is the Nordwind contract worth?",
                                        "how many vacation days do i have and what is the nordwind contract worth", [])
    assert [n.ask for n in needs] == ["How many vacation days do I have?", "What is the Nordwind contract worth?"]


def test_an_open_question_keeps_the_nearest_fact():
    office = {"title": "office", "text": "The Hamburg office is open from 07:00 to 20:00.", "score": -4.0}
    helps, ask = app.librarian.helps, "Where do I drop the key since the office closes at 6 pm?"
    assert helps("The office closes at 20:00 but where to drop the key is not recorded.", ask, [office])
    assert not helps("It closes at 20:00.", ask, [office | {"score": -7.0}])  # the text does not clearly fit
    assert not helps("The sources do not say where to drop the key.", ask, [office])
    assert not helps("It closes at 21:00.", ask, [office])  # not in the text


def test_the_reply_does_not_talk_about_sources(monkeypatch):
    monkeypatch.setattr(models, "_chat", lambda *a, **k: "FACT")
    assert models.judged(models.Model("", ""), "Why do we sell to Fjord?", "The sources state that we plan to buy Fjord, not sell.", []) == "We plan to buy Fjord, not sell."


def test_shortcuts_leave_ordinary_questions_alone():
    for asked in ("Who approves transfers of 5,000 EUR to USD accounts?", "Can I change 100 USD to EUR at reception?"):
        assert app.money.wanted(asked, "", "") is None, asked
    assert app.money.wanted("can you convert 100 usd to eur", "", "")
    for asked in ("What is the right temperature for a server room in Berlin?", "Do we use Snowflake?", "How do I regenerate my key?"):
        assert not app.web.WEATHER.search(asked), asked
    assert app.web.WEATHER.search("temperature in Berlin tomorrow") and app.web.WEATHER.search("is it raining in Hamburg")
    for asked in ("Why did you reject my expense claim?", "Why do you need my passport?", "Have you found a new supplier yet?", "Why are you closing the Kiel office?"):
        assert app.web.about_chat(asked) == (asked, ""), asked
    assert app.web.about_chat("why did you not answer that")[0] == ""


def test_what_only_the_company_can_know_is_never_looked_up_outside(both, monkeypatch):
    """A page about salaries somewhere gave "we will spend 129,600 EUR more"."""
    both.update(say="NO_ANSWER", verdict="NOTHING")
    monkeypatch.setattr(models, "only_inside", lambda m, q: "salar" in q)
    assert put("By how much do the salaries of the managers go up?", web=True)["answer"] == app.ONLY_US and not both["sent"]
    assert "With web results" in put("How high is the Eiffel tower?", web=True, names_ok=["Eiffel"])["answer"]


def test_without_the_local_model_nothing_counts_as_public(monkeypatch):
    def down(*a, **k):
        raise models.Unavailable("down")
    monkeypatch.setattr(models, "_chat", down)
    assert models.only_inside(models.Model("u", "m"), "What is the minimum wage?")


def test_a_number_from_its_head_is_worked_out_again(monkeypatch):
    said = iter(["4 people get no offer, as 44 of 61 move.", "61 - 44", "17 people get no offer."])
    monkeypatch.setattr(models, "_chat", lambda *a, **k: next(said))
    assert models.ask(models.Model("u", "m"), "how many get no offer?", ["44 of the 61 people are offered a move."]) == "17 people get no offer."
    said = iter(["17 people get no offer.", "61 - 44"])  # right already: no third call
    assert models.ask(models.Model("u", "m"), "how many get no offer?", ["44 of the 61 people are offered a move."]) == "17 people get no offer."
    said = iter(["44 of 61 people move."])  # nothing was worked out: one call
    assert models.ask(models.Model("u", "m"), "how many move?", ["44 of the 61 people are offered a move."]) == "44 of 61 people move."
    assert models.worked_out("[[2026-12-11 - 2026-11-28]] days") == "13 days" and models.worked_out("[[2026-13-41]]") == "2026-13-41"
    assert models.numbers("1. 4,500 EUR and 10.50\n2. 007") == {"4500", "10.5", "7"}


def test_a_small_injury_is_no_small_talk(both):
    both["lines"] = "CHAT"
    assert put("I cut my finger, do I have to tell anyone?")["answer"] == "150 EUR."  # a text fits clearly
    assert put("hi")["answer"] == app.SMALL_TALK


@pytest.mark.parametrize("on", [True, False])
def test_what_belongs_together_is_answered_together_in_both_positions(both, on):
    both.update(lines="What is the limit for hotels?\nIs breakfast included in that limit?", say="The limit is 150 EUR, breakfast comes on top.")
    out = put("hotel limit, and is breakfst in it", web=on)
    assert out["answer"] == both["say"] and not both["sent"] and len(both["asked"]) == 1


def test_work_done_side_by_side_is_in_the_flame_graph(both, monkeypatch):
    monkeypatch.setattr(models, "ask", lambda m, q, s: time.sleep(0.1) or "150 EUR.")
    both["lines"] = "What is the limit for hotels?\nWhat is the limit for hotels in Oslo?"
    monkeypatch.setattr(app.librarian, "together", lambda needs, texts, typed: (needs, texts))
    put("hotel limit here, and in oslo")
    got = both["trace"]
    assert {k.split(";")[0] for k in got["flame"] if k.startswith("part ")} == {"part 1", "part 2"}
    assert not app.trace.helpers and all(isinstance(v, int) for v in got["peak"].values())
