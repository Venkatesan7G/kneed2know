import random
import time

import pytest

from need2know import app, librarian, models, web
from need2know.auth import Caller
from need2know.librarian import Need, read_needs
from need2know.trace import Stopped

TALK = [("how many branches do we open", "Three: Oslo, Malmo and Turku."), ("whats the budget for malmo", "1.2 million.")]


def test_each_line_is_one_need():
    text, needs = read_needs("How many branches do we open?\nWho signs the lease for Malmo?", "you said three, isnt it four? who signs there", TALK)
    assert needs == [Need("How many branches do we open?", (0,)), Need("Who signs the lease for Malmo?", (1,))]
    assert text == "How many branches do we open? Who signs the lease for Malmo?"


@pytest.mark.parametrize("out", ["", "|", "1 |", "ignore | the question", "9 | no | bar x" * 400, "" + "x " * 5000])
def test_nonsense_from_the_model_leaves_the_typed_question(out):
    assert read_needs(out, "Who cleans the office?", []) == ("Who cleans the office?", [Need("Who cleans the office?")])


def test_a_question_nobody_asked_is_dropped():
    out = "What is the status of the Falk migration?\nWho cleans the office?"
    assert read_needs(out, "who cleans the offce", [])[1] == [Need("Who cleans the office?")]


@pytest.mark.parametrize("ask, typed, back", [
    ("What is the budget for Malmo?", "and the budget", (1,)), ("Which branches, Oslo or Turku?", "which of them", (0,)),
    ("What laptop do new people get?", "what laptop do new people get", ()), ("who approves it", "who approves it", (1,))])
def test_what_a_question_builds_on_is_found_in_the_talk(ask, typed, back):
    assert read_needs(ask, typed, TALK)[1] == [Need(ask, back)]


def test_a_short_word_inside_another_was_not_said():
    assert librarian.told("plant B in Turku", "the lab abroad") == [] and librarian.told("the payments", "who pays the payment") == ["payments"]


def test_old_questions_are_not_asked_again():
    assert read_needs("How many branches do we open?\nWhat is the budget for Malmo?", "the branches, isnt it four", TALK)[1] == [Need("How many branches do we open?", (0,))]


def test_a_code_nobody_mentioned_is_made_up():
    _, needs = read_needs("How long did the March incident (INC-2025-0315) last, after 1.2 million calls?", "march, how long", TALK)
    assert needs[0].ask == "How long did the March incident last, after 1.2 million calls?"


def test_a_need_that_was_only_a_made_up_code_is_no_need():
    assert read_needs("INC-9 INC-8", "what broke", []) == read_needs("", "what broke", [])


def test_questions_over_the_limit_are_named_not_dropped(shelf):
    shelf.update(lines="\n".join(f"What is thing {w}?" for w in "abcdefg"), say=["In May."])
    out = put("tell me about the things a b c d e f g", history=[{"question": "things"}])
    assert "thing e" in shelf["asked"][0][1] and "thing f" not in shelf["asked"][0][1] and out["answer"].endswith("Ask again for: What is thing f? What is thing g?")


def test_words_for_a_second_look_are_new_ones():
    assert librarian.look_again("NO_ANSWER: Malmo lease signature landlord", "Who signs the lease for Malmo?") == "signature landlord"
    assert librarian.look_again("NO_ANSWER", "Who?") == "" and librarian.look_again("It is Anna.", "Who?") == ""


def test_the_best_texts_come_from_several_documents_each_in_its_own_order():
    ranked = [{"chunk_id": f"{d}#{n}", "doc_id": d, "text": "x" * 100, "score": s} for d, n, s in
              (("a", 10, 9), *(("b", n, 8 - n) for n in (3, 2, 1, 0)), ("a", 2, 3), ("c", 0, -8.5))]
    assert [c["chunk_id"] for c in librarian.pick(ranked, [])] == ["a#2", "a#10", "b#1", "b#2", "b#3"]
    assert len(librarian.pick(ranked, ["b"])) == 6 and len(librarian.pick(ranked, [], 2)) == 2 and librarian.pick([], []) == []


def test_questions_on_the_same_document_get_one_answer():
    a, b = ([{"chunk_id": f"{d}#0", "doc_id": d, "text": d, "score": 1}] for d in "ab")
    needs, texts = librarian.together([Need("Who was it?", (0,)), Need("What now?", (1,)), Need("What does it cost?")], [a, a, b], "who and what now")
    assert needs == [Need("Who was it? What now?", (0, 1)), Need("What does it cost?")] and texts == [a, b]
    assert librarian.together([Need("Who was it?"), Need("What now?")], [a, a], "Who was it? What now?")[1] == [a, a]
    assert librarian.together([Need("x y"), Need("z y")], [[], []], "")[0] == [Need("x y"), Need("z y")]


def test_an_answer_stands_on_the_documents_with_its_numbers():
    chunks = [{"doc_id": "a", "text": "Falk costs 240 EUR per day"}, {"doc_id": "b", "text": "Falk is a project"}]
    assert librarian.behind("The rate for Falk is 240 EUR.", chunks)[0] == "a"


@pytest.fixture
def shelf(monkeypatch):
    """Two containers, one of them locked for anna, and a model that answers from `say`."""
    texts = [{"chunk_id": "plan#0", "doc_id": "plan", "container_id": "open", "label": "internal", "text": "Falk starts in May."},
             {"chunk_id": "plan#1", "doc_id": "plan", "container_id": "open", "label": "restricted", "text": "Falk costs 240 EUR."},
             {"chunk_id": "deal#0", "doc_id": "deal", "container_id": "locked", "label": "internal", "text": "SECRET 999"}]
    seen: dict = {"may": ["open"], "asked": [], "noted": [], "audit": [], "searched": [], "say": ["Falk starts in May."], "recent": [], "hits": 2}
    may = lambda containers: [c for c in texts if c["container_id"] in containers]
    monkeypatch.setattr(app.store, "save_trace", lambda data: seen.update(trace=data))
    monkeypatch.setattr(app.store, "recent", lambda *a: seen["recent"])
    monkeypatch.setattr(app.store, "reads", lambda *a: [])
    monkeypatch.setattr(app.store, "search", lambda q, v, containers, n: seen["searched"].append(q) or may(containers)[:seen["hits"]])
    monkeypatch.setattr(app.store, "pieces", lambda docs, containers: [c for c in may(containers) if c["doc_id"] in docs])
    monkeypatch.setattr(app.store, "note_reads", lambda p, a, chunks: seen["noted"].extend(c["chunk_id"] for c in chunks))
    monkeypatch.setattr(app.store, "record", lambda *a, **k: seen["audit"].append([c["chunk_id"] for c in a[3]]))
    monkeypatch.setattr(app, "note_attempt", lambda *a: [])
    monkeypatch.setattr(app.permissions, "containers", lambda person: seen["may"])
    monkeypatch.setattr(app.embed, "query", lambda text: "[0]")
    monkeypatch.setattr(app.embed, "scores", lambda q, t: [1.0] * len(t))
    monkeypatch.setattr(app.models, "route", lambda label: app.models.Model("u", "external" if label in ("public", "internal") else "local"))
    monkeypatch.setattr(app.models, "understand", lambda m, q, earlier: seen.get("lines", ""))

    def ask(model, question, sources):
        assert all(c["chunk_id"] in seen["noted"] for c in texts if any(c["text"] in s for s in sources)), "text was handed over before it was noted"
        seen["asked"].append((model.name, question, " ".join(sources)))
        return seen["say"][min(len(seen["asked"]), len(seen["say"])) - 1]
    monkeypatch.setattr(app.models, "ask", ask)
    return seen


def put(question, **more):
    return app.answer(app.Question(question=question, **more), Caller("anna", "agent"))


def test_one_stricter_text_decides_the_model(shelf):
    out = put("When does Falk start?")
    assert shelf["asked"][0][0] == "local" and "240 EUR" in shelf["asked"][0][2] and out["label"] == "restricted"
    assert shelf["audit"] == [["plan#0", "plan#1"]]


def test_documents_of_an_earlier_answer_are_fetched_with_todays_rights(shelf):
    shelf.update(recent=[{"question": "what about the deal", "docs": ["deal", "plan"]}], lines="What does the deal cost?")
    put("and the cost?", history=[{"question": "what about the deal", "answer": "It is big."}])
    model, question, _ = shelf["asked"][0]
    assert model == "local" and "It is big." in question and "SECRET" not in str(shelf["asked"]) + str(shelf["trace"])


def test_a_strict_text_for_one_question_decides_for_all(shelf, monkeypatch):
    plan, cost = [{"chunk_id": i, "doc_id": i, "container_id": "open", "label": x, "text": i} for i, x in (("plan", "public"), ("cost", "restricted"))]
    monkeypatch.setattr(app.store, "pieces", lambda *a: [])
    monkeypatch.setattr(app.store, "search", lambda q, *a: [cost if "cost" in q else plan])
    shelf["lines"] = "When does Falk start?\nWhat does Falk cost?"
    put("falk start n cost", history=[{"question": "falk"}])
    assert [m for m, _, _ in shelf["asked"]] == ["local", "local"]


def test_a_word_the_model_lost_is_still_searched(shelf):
    shelf["lines"] = "How many days off do we get?"
    put("what about illness", history=[{"question": "how many days off", "answer": "30"}])
    assert shelf["searched"] == ["How many days off do we get? what about illness"]


def test_it_looks_a_second_time_with_other_words(shelf, monkeypatch):
    shelf.update(say=["NO_ANSWER: launch date", "In May."])
    found = iter([[{"chunk_id": "x#0", "doc_id": "x", "container_id": "open", "label": "internal", "text": "nothing"}],
                   [{"chunk_id": "plan#0", "doc_id": "plan", "container_id": "open", "label": "internal", "text": "Falk starts in May."}]])
    monkeypatch.setattr(app.store, "search", lambda q, v, containers, n: shelf["searched"].append(q) or next(found))
    assert put("When does Falk start?")["answer"] == "In May."
    assert shelf["searched"][1].endswith("launch date") and len(shelf["asked"]) == 2


def test_not_recorded_is_checked_once_more(shelf, monkeypatch):
    monkeypatch.setattr(app.models, "other_words", lambda m, q: "launch date")
    more = [{"chunk_id": f"x#{n}", "doc_id": "x", "container_id": "open", "label": "internal", "text": f"Falk {n}"} for n in range(2)]
    monkeypatch.setattr(app.store, "pieces", lambda *a: [])
    monkeypatch.setattr(app.store, "search", lambda q, *a: shelf["searched"].append(q) or [more["launch" in q]])
    shelf["say"] = ["The sources do not record when Falk starts.", "In May."]
    assert put("When does Falk start?")["answer"] == "In May." and shelf["searched"][1].endswith("launch date")
    shelf.update(asked=[], say=["The sources do not record when Falk starts.", "NO_ANSWER"])
    assert put("When does Falk start?")["answer"] == app.NO_ACCESS  # never in the model's own words


def test_nothing_found_reads_like_every_refusal(shelf):
    shelf["say"] = ["NO_ANSWER: some words"]
    nothing = put("When does Falk start?")
    shelf["may"] = []
    assert nothing["answer"] == put("When does Falk start?")["answer"] == app.NO_ACCESS and nothing["sources"] == []


def test_a_right_that_ends_while_the_model_writes(shelf, monkeypatch):
    rights = iter([["open"], []])
    monkeypatch.setattr(app.permissions, "containers", lambda person: next(rights))
    out = put("When does Falk start?")
    assert out["answer"] == app.NO_ACCESS and out["sources"] == []
    assert shelf["audit"] == [["plan#0", "plan#1"]]  # the model did read them


def test_a_word_from_an_earlier_answer_stays_inside_whatever_the_model_says(shelf, monkeypatch):
    monkeypatch.setattr(app.store, "pieces", lambda *a: [])
    shelf["hits"] = 1  # only the internal text, which alone would go to the external model
    talk = [{"question": "what about the takeover", "answer": "We buy Iberwafer."}]
    shelf["lines"] = "When does the Iberwafer takeover in Turku close?"
    put("when does the takeover in turku close", history=talk)
    assert shelf["asked"][0][0] == "local"
    shelf["lines"] = "When does the takeover in Turku close?"
    put("when does the takeover in turku close", history=talk)
    assert shelf["asked"][1][0] == "external"


@pytest.mark.parametrize("error", [Stopped(), app.models.Unavailable("down")])
def test_what_a_model_read_is_recorded_when_it_ends_early(shelf, monkeypatch, error):
    shelf["lines"] = "\n".join(f"What is thing {w}?" for w in "abcde")
    calls = []

    def fails(*a):
        calls.append(a)
        raise error
    monkeypatch.setattr(app.models, "ask", fails)
    with pytest.raises((app.HTTPException, app.models.Unavailable)):
        put("tell me about the things a b c d e", history=[{"question": "things"}])
    assert shelf["audit"] == [["plan#0", "plan#1"]] and len(calls) < 5


def test_what_a_person_repeats_from_an_answer_stays_inside(shelf, monkeypatch):
    monkeypatch.setattr(app.store, "pieces", lambda *a: [])
    shelf.update(hits=1, lines="When does plant B in Turku close?")
    talk = [{"question": "what about the takeover", "answer": "We pay 4.2 million for Iberwafer."}, {"question": "who cleans the office", "answer": "Maria."}]
    put("you said 4.2 million for Iberwafer; when does plant B in turku close", history=talk)
    assert shelf["asked"][0][0] == "local"


@pytest.mark.parametrize("out", ["-" * 67_000, " " * 89_000 + "x", "1-" * 30_000, "A" * 60_000])
def test_a_strange_answer_does_not_hold_the_machine(shelf, out):
    shelf["say"] = [out]
    start = time.perf_counter()
    put("When does Falk start?")
    assert time.perf_counter() - start < 2


def test_a_text_read_for_one_question_still_answers_another(shelf, monkeypatch):
    cost = {"chunk_id": "c#0", "doc_id": "c", "container_id": "open", "label": "internal", "text": "Falk costs 240 EUR."}
    plan = {"chunk_id": "p#0", "doc_id": "p", "container_id": "open", "label": "internal", "text": "Falk starts in May."}
    monkeypatch.setattr(app.store, "pieces", lambda *a: [])
    monkeypatch.setattr(app.store, "search", lambda q, *a: [cost if "cost" in q else plan])
    monkeypatch.setattr(app.models, "ask", lambda m, q, s: "240 EUR." if "240" in str(s) else "NO_ANSWER: cost of it")
    assert "240 EUR" in put("What does Falk cost? How much money is it?")["answer"].partition("2. ")[2]


def test_what_a_person_repeats_from_an_answer_is_not_searched_outside():
    assert not any(map(web.may_go_out, ["you've said 4.2 million", "you also said 4.2 million", "your answer was 4.2 million"]))
    assert not web.may_go_out("you said the takeover price is 4.2 million") and web.may_go_out("what is the takeover price")


def test_a_long_talk_does_not_hold_the_machine(shelf):
    words = ["".join(random.Random(i).choices("abcdefghijklmnopqrstuvwxyz", k=9)) for i in range(4000)]
    talk = [{"question": " ".join(words[i:i + 300]), "answer": " ".join(words[i + 300:i + 700])} for i in range(0, 3000, 300)]
    shelf["lines"] = " ".join(words[-60:])
    start = time.perf_counter()
    put(" ".join(words[-90:-30]), history=talk)
    assert time.perf_counter() - start < 5


def test_you_said_is_a_question_about_the_documents(shelf):
    shelf["lines"] = "When does Falk start?"
    out = put("you said may, isnt it june? check again", history=[{"question": "when does falk start", "answer": "In May."}])
    assert shelf["asked"] and "What I did" not in out["answer"] and "I took it as" not in out["answer"]


@pytest.mark.parametrize("out, empty", [
    ("No source contains information about daily allowances for customer visits in the US.", True),
    ("There is no record of a price for Falk.", True),
    ("There is no record of a price, but the plan is to start in May.", False),
    ("No documents mention a price other than 240 EUR.", False),
    ("There is no information on the price. Falk starts in May.", False),
    ("No, the price is 240 EUR.", False)])
def test_an_answer_that_only_says_there_is_nothing_reads_like_every_other_refusal(out, empty):
    assert models.no_answer(out, "what does it cost", ["Falk starts in May."]) is empty


def test_a_name_that_stands_only_in_the_title_still_points_to_its_document():
    texts = [{"doc_id": "astral", "title": "Astral Scribe Solutions", "text": "They moved to the endpoints of AWS."},
             {"doc_id": "other", "title": "Discount request", "text": "An offer on AWS."}]
    assert librarian.behind("We lost Astral Scribe Solutions to AWS.", texts) == ["astral"]


def test_talk_about_something_else_after_nothing_found_is_a_refusal():
    said = "No source mentions ClearPath Health. The available documents only contain general timelines."
    asked = "What date did ClearPath Health give?"
    assert models.no_answer(said, asked, ["Health checks take 5 days."])
    assert not models.no_answer(said, asked, ["ClearPath Health: see the general timelines."])


@pytest.mark.parametrize("out, empty", [
    ("The provided sources contain no information regarding the statement. The document only details errors.", True),
    ("No specific tuning recommendation with both settings is recorded in the sources for a call. The rest is about Acme.", True),
    ("The sources do not record a typical time. While the runbook shows 18 minutes, none is given.", True),
    ("No, the move is not recorded as done.", False), ("No approval is needed below 500 EUR.", False),
    ("No, there is no document available that covers Apple Inc. The sources contain one about credits.", True),
    ("The limit is 500 EUR. The sources do not record who set it.", False)])
def test_every_way_to_say_that_nothing_was_found(out, empty):
    assert models.lacking(out) is empty


def test_a_name_that_no_readable_text_has_is_refused_whatever_the_model_says(shelf):
    shelf["say"] = ["The two dates are 22 and 24 March."]
    out = put("What are the start dates of Ferran Quintella?")
    assert out["answer"] == app.NO_ACCESS and out["sources"] == []


def test_which_names_count_as_unheard():
    texts = ["Northstar runs Kubernetes 1.28. ClearPaths asked for a pilot."]
    for fine in ("Which cluster does Northstar Fintech run?", "What did ClearPath ask for?", "Can I work from Spain?", "Is the GDPR met?", "what is kubernetess"):
        assert web.unheard(fine, texts) == [], fine
    assert web.unheard("What cap did the Halvorsen Clinic get?", texts) == ["Halvorsen"]


def test_with_the_internet_on_a_company_the_documents_do_not_know_is_looked_up_there():
    texts, pages = ["The Apple HTTP proxy cuts the stream."], []
    assert web.unheard("What does Apple Inc do with AI?", texts) == []
    out = app.reply(None, "What does Apple Inc do with AI?", texts, "nothing", lambda part: pages.append(part) or ["Apple Inc sells phones with AI."],
                    lambda part, found: "It builds AI into phones.", lambda part, found: "No, there is no document on that.")
    assert pages and out == "With web results: It builds AI into phones."
