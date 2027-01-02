import re
import time
from datetime import date

import pytest

from need2know import app, fetch, models, money, settings, web
from need2know.auth import Caller
from need2know.models import Unavailable


@pytest.fixture(autouse=True)
def anybody_could_look_it_up(monkeypatch):
    """The model call that decides this has its own tests in test_one_path.py. Here it says yes, so that the rules in code are what is tested."""
    monkeypatch.setattr(models, "only_inside", lambda m, q: False)


def test_no_searxng_means_no_search():
    with pytest.raises(Unavailable):
        web.search("anything", env={})


@pytest.mark.parametrize("on", [True, False])
def test_only_the_question_goes_out(monkeypatch, on):
    sent, seen, rows = [], [], []
    chunk = {"chunk_id": "c1", "doc_id": "d1", "container_id": "x", "label": "restricted", "text": "SECRET"}
    page = {"url": "https://example.org", "title": "t", "snippet": "public fact"}
    monkeypatch.setattr(app.store, "save_trace", lambda data: None)
    monkeypatch.setattr(app.permissions, "containers", lambda person: ["x"])
    monkeypatch.setattr(app.embed, "query", lambda text: "[0]")
    monkeypatch.setattr(app.embed, "scores", lambda q, texts: [1.0] * len(texts))
    monkeypatch.setattr(app.web.fetch, "read_all", lambda urls: {})
    monkeypatch.setattr(app.store, "search", lambda *a: [chunk])
    monkeypatch.setattr(app.store, "pieces", lambda *a: [chunk])
    monkeypatch.setattr(app.store, "record", lambda *a, **k: rows.append(a))
    monkeypatch.setattr(app.web, "search", lambda q: sent.append(q) or [page])
    monkeypatch.setattr(app.models, "route", lambda label: app.models.Model("u", f"model-for-{label}"))
    monkeypatch.setattr(app.models, "ask", lambda m, q, sources: seen.extend(sources) or "ok")

    out = app.answer(app.Question(question="latest q?", web=on), Caller("anna", "agent"))

    assert sent == (["latest q?"] if on else [])
    assert out["model"] == "model-for-restricted"  # web text never loosens the label
    assert ("public fact" in " ".join(seen)) is on and ("web_sources" in out) is on
    assert len(rows) == (2 if on else 1)


def test_parts_are_pieces_of_what_was_typed():
    typed = ("what are the discounts offered by us, and how does it affect the salary budget, "
             "and finally whats the latest trend on apple stock in q4 and expectations in q1 2027")
    got = web.parts(typed)
    assert len(got) == 3 and all(p in typed for p in got) and "expectations in q1" in got[2]
    assert web.parts("What is the holiday policy?") == ["What is the holiday policy?"]


def test_one_unanswerable_part_does_not_sink_the_rest(monkeypatch):
    monkeypatch.setattr(app.models, "ask", lambda m, q, s: "NO_ANSWER" if "apple" in q else "12% discount.")
    out = app.reply(None, "what discounts do we offer, and what is the apple stock trend", ["doc"], "nothing")
    assert "12% discount." in out and "Not covered" in out
    assert app.reply(None, "what is the apple stock price", ["doc"], "nothing") == "nothing"


def test_what_the_documents_answer_never_goes_to_the_web(monkeypatch):
    sent: list[str] = []
    monkeypatch.setattr(app.models, "ask", lambda m, q, s: "12% discount.")
    assert app.reply(None, "what discounts do we offer", ["doc"], "nothing", lambda q: sent.append(q) or []) == "12% discount."
    assert sent == []


def test_questions_about_the_company_stay_inside(monkeypatch):
    sent: list[str] = []
    monkeypatch.setattr(app.models, "ask", lambda m, q, s: "NO_ANSWER")
    typed = ("whats the salary budget growth this year and how many employees in our org, "
             "and whats the budget growth in this org compared to google")
    assert len(web.parts(typed)) == 3
    app.reply(None, "how many employees in our org", ["doc"], "nothing", lambda q: sent.append(q) or [])
    assert sent == []
    app.reply(None, typed, ["doc"], "nothing", lambda q: sent.append(q) or [])
    assert "whats the budget growth in this org compared to google" in sent
    assert not any("employees" in q for q in sent)


def test_unrelated_parts_are_not_joined():
    typed = "can i reach the main office by 5pm\nand on other note whats the last deal that was closed this year"
    asked = web.parts(typed)
    assert web.query_for(asked, 1) == "whats the last deal that was closed this year"


def test_web_answers_are_marked(monkeypatch):
    monkeypatch.setattr(app.models, "ask", lambda m, q, s: "fact" if "page" in s else "NO_ANSWER")
    assert app.reply(None, "who won the cup", ["doc"], "nothing", lambda q: ["page"]) == "With web results: fact"


def test_what_may_leave_is_typed_now_or_was_sent_before():
    typed = "whats the weather in Hamburg now, will i need a raincoat tomorrow"
    assert web.leaving("What is the weather in Hamburg?", typed, []) == "What is the weather in Hamburg?"
    assert web.leaving("What is the weather in Hamburg for the Nordwind deal?", typed, []) == "whats the weather in Hamburg now, will i need a raincoat tomorrow"
    assert web.leaving("How many employees does Nordwind have in our org?", "how many people in our org", []) is None
    moody = "ugh, my boss yelled at me, anyway what is the minimum wage in austria"
    assert web.leaving("What is the minimum wage in Austria?", moody, []) == "What is the minimum wage in Austria?"
    assert "boss" not in web.outside_words(moody)
    assert web.leaving("What is the minimum wage in France?", "and in france", [web.outside_words(moody)]) == "What is the minimum wage in France?"


def test_a_planned_search_drops_words_from_the_part_about_the_company():
    typed = "what discount does our Nordwind deal have, and what is the best crm software"
    queries = ["best crm software 2026", "crm for Nordwind"]
    assert web.allowed(queries, typed) == ["best crm software 2026"]


def test_the_planner_is_only_shown_what_may_leave(monkeypatch):
    shown: list[str] = []
    monkeypatch.setattr(app.store, "save_trace", lambda data: None)
    monkeypatch.setattr(app.store, "record", lambda *a, **k: None)
    monkeypatch.setattr(app.permissions, "containers", lambda person: [])
    monkeypatch.setattr(app.embed, "query", lambda text: "[0]")
    monkeypatch.setattr(app.store, "search", lambda *a: [])
    monkeypatch.setattr(app.web, "search", lambda q: [])
    monkeypatch.setattr(app.models, "route", lambda label: app.models.Model("u", "m"))
    monkeypatch.setattr(app.models, "understand", lambda m, q, earlier: "What to do about the Nordwind runway?")
    monkeypatch.setattr(app.models, "searches", lambda m, part, message, earlier: shown.extend([part, message, *earlier]) or [])
    monkeypatch.setattr(app.models, "suggest", lambda m, message, earlier, web, topics: ["What do companies do when money runs out?"])
    history = [{"question": "how long is the Nordwind runway", "web": False}, {"question": "minimum wage in france", "web": True}]
    app.answer(app.Question(question="usual ways to handle a situation like this", web=True, history=history), Caller("anna", "agent"))
    assert shown == ["usual ways to handle a situation like this"] * 2 + ["minimum wage in france"]
    shown.clear()  # no topic of its own: ask back, and nothing is planned or sent
    out = app.answer(app.Question(question="search online for the same", web=True, history=history[:1]), Caller("anna", "agent"))
    assert shown == [] and out["answer"] == app.ASK_BACK
    assert out["suggestions"] == ["What do companies do when money runs out?"]
    assert not web.only_points("search online for cash flow tips") and not web.only_points("what is the same")


def test_the_best_text_wins_even_from_far_down(monkeypatch):
    chunks = [{"chunk_id": str(i), "text": f"text {i}.", "title": "Report"} for i in range(50)]

    def ids(score) -> list[str]:
        monkeypatch.setattr(app.embed, "scores", lambda q, texts: [score(t) for t in texts])
        return [c["chunk_id"] for c in app.relevant([("q", chunks)], 3)]
    assert ids(lambda t: 5.0 if "text 37." in t else -11.0 if "text 1." in t else -3.0) == ["37", "0", "2"]
    assert ids(lambda t: 4.0 if "text 37." in t else -7.9) == ["37"]  # noise beside a clear match
    assert ids(lambda t: -7.9) == ["0", "1", "2"]  # the best there is, so it is kept
    assert ids(lambda t: -11.0) == []
    assert len(app.relevant([("q", chunks)], 3, web_too=False)) == 1  # the model still gets the best one


def test_each_part_is_searched_and_keeps_its_best_text(monkeypatch):
    asked = []

    def find(part, vector, allowed, limit):
        asked.append((part, allowed, limit))
        return [{"chunk_id": f"{len(asked)}-{n}", "text": f"text {n}", "title": ""} for n in range(limit)]
    monkeypatch.setattr(app.store, "search", find)
    monkeypatch.setattr(app.embed, "query", lambda q: [0.0])
    # the texts of the first part all fit better than those of the second
    monkeypatch.setattr(app.embed, "scores", lambda q, texts: [(5.0 if "vacation" in q and "bonus" not in q else 1.0) - n / 100 for n, _ in enumerate(texts)])
    found = app.look_up("How many vacation days do new employees get? What bonus does the sales team earn?", ["c"])
    assert [(a, n) for _, a, n in asked] == [(["c"], 15), (["c"], 15)]
    assert [c["chunk_id"] for c in app.relevant(found, 4)] == ["1-0", "2-0", "1-1", "2-1"]
    asked.clear()
    app.look_up("How many vacation days do new employees get? Who approves that?", ["c"])
    assert asked[1][0] == "How many vacation days do new employees get Who approves that"
    asked.clear()
    app.look_up("How many vacation days do we get? What delivery time did the Hamburg customer want for their pallets?", ["c"])
    assert asked[1][0].startswith("What delivery time")


def test_a_forecast_is_put_into_days_by_code():
    def hour(at, temp, condition):
        return {"datetime": {"datetime": at}, "temperature": {"val": temp}, "condition": condition}
    answer = {"current": {"location": {"name": "Hamburg", "country_code": "DE"}, **hour("", 7.9, "light rain")},
              "forecasts": [hour("2026-12-24T21:00:00", 8, "cloudy"), hour("2026-12-25T09:00:00", 5, "light rain"),
                            hour("2026-12-25T10:00:00", 9, "cloudy")]}
    text = web.forecast(answer, date(2026, 12, 24))
    assert "Today, Thursday 24 December: 8 to 8 °C, cloudy. Dry." in text
    assert "Tomorrow, Friday 25 December: 5 to 9 °C, light rain, cloudy. Rain or snow in 1 of 2 hours." in text


@pytest.mark.parametrize("typed, place", [("whats the weather in hamburg now, will i need a coat", "hamburg"),
                                          ("weather in New York tomorrow", "New York"), ("is rain good for the garden", None)])
def test_the_place_is_taken_from_the_typed_words(typed, place):
    found = web.PLACE.search(typed)
    assert (found and found[1]) == place


def test_the_public_model_never_sees_company_text(monkeypatch):
    outside: list[str] = []
    monkeypatch.setattr(app.models, "ask", lambda m, q, s: "NO_ANSWER")
    for question in ("who won the cup", "is our discount typical compared to the industry"):
        app.reply(None, question, ["SECRET"], "nothing", lambda q: ["page"], lambda q, s: outside.extend(s) or "NO_ANSWER")
    assert outside == ["page", "page"]


def test_a_useless_rewrite_is_ignored():
    typed = "on accusation what are the rules to follow"
    better = "What are the rules to follow on an acquisition?"
    assert web.understood(better, typed, []) == better
    for useless in ("", "fake answer", "x" * 5000):
        assert web.understood(useless, typed, []) == typed
    earlier = "how long is the warranty on our panels"
    assert web.understood("How long is the warranty on our panels?", "that was not the answer", [earlier]) != "that was not the answer"


def test_what_the_documents_leave_open_is_looked_up(monkeypatch):
    monkeypatch.setattr(app.models, "ask", lambda m, q, s: "It ends in 2027." if s == ["page"] else "We run 14, but it does not specify the end.")
    typed = "when does our version reach end of life compared to public plans"
    assert app.reply(None, "when does that version end", ["doc"], "nothing", lambda q: ["page"]) == "With web results: It ends in 2027."
    assert "We run 14" in app.reply(None, "when does that version end", ["doc"], "nothing", lambda q: [])
    assert "We run 14" in app.reply(None, typed, ["doc"], "nothing")


def test_words_from_an_inside_question_do_not_go_out(monkeypatch):
    sent: list[str] = []
    monkeypatch.setattr(app.store, "save_trace", lambda data: None)
    monkeypatch.setattr(app.store, "record", lambda *a, **k: None)
    monkeypatch.setattr(app.permissions, "containers", lambda person: [])
    monkeypatch.setattr(app.embed, "query", lambda text: "[0]")
    monkeypatch.setattr(app.store, "search", lambda *a: [])
    monkeypatch.setattr(app.web, "search", lambda q: sent.append(q) or [])
    monkeypatch.setattr(app.models, "route", lambda label: app.models.Model("u", "m"))
    monkeypatch.setattr(app.models, "understand", lambda m, q, earlier: "Is Nordwind reliable as a customer?")
    monkeypatch.setattr(app.models, "searches", lambda m, part, message, earlier: [part])
    history = [{"question": "what is the Nordwind customer deal worth", "web": False, "answer": "Nordwind pays 240,000"}]
    app.answer(app.Question(question="is it reliable as a customer", web=True, history=history), Caller("anna", "agent"))
    assert sent == ["reliable as a customer"]  # typed words only; nothing from the inside question or its answer


def test_only_public_addresses_are_read(monkeypatch):
    for address in ("127.0.0.1", "10.1.2.3", "172.18.0.5", "192.168.1.1", "169.254.169.254", "0.0.0.0", "100.64.0.1"):
        monkeypatch.setattr(fetch.socket, "getaddrinfo", lambda *a, address=address: [(0, 0, 0, "", (address, 0))])
        assert fetch._read("https://looks-public.example/") == []
        with pytest.raises(ValueError):
            fetch.public_address("looks-public.example")
    for url in ("file:///etc/passwd", "http://example.org:8080/", "http://user:pw@example.org/"):
        with pytest.raises(ValueError):
            fetch.get(url)


def test_page_text_skips_menus_and_scripts():
    page = "<nav>Menu</nav><script>x()</script><h1>Holidays</h1><table><tr><td>3 October</td><td>German Unity Day</td></tr></table>"
    assert fetch.passages(page) == ["Holidays 3 October | German Unity Day"]


def test_questions_about_the_chat_are_told_apart():
    typed = "ok, what are the rules for this and who do i talk to, btw why did you not give me the answer earlier when i asked it"
    rest, chat = web.about_chat(typed)
    assert "rules for this" in rest and "why did you not" in chat and "why" not in rest
    assert web.about_chat("i asked 3 questions ?") == ("", "i asked 3 questions")
    assert web.about_chat("why cant you check the traffic for the new site")[0] == ""
    for other in ("what did the customer say about the warranty", "who do i ask about leave", "how do i give notice"):
        assert web.about_chat(other) == (other, "")


def test_search_words_without_question_words():
    assert web.tidy("whats the typical pay % increase across the industry") == "typical pay % increase across the industry"
    assert web.tidy("minimum wage France 2026") == "minimum wage France 2026"
    assert web.tidy("who is it") == "who is it"


def test_company_words_stay_inside(monkeypatch):
    monkeypatch.setattr(settings, "current", settings.Settings(words="SLA = service level agreement\nFalcon = purchase of Fjord\nbroken line"))
    assert settings.expand("what is our sla?") == "what is our sla (service level agreement)?"
    assert settings.expand("translate this") == "translate this"
    assert web.leaving(settings.expand("news about falcon"), "news about falcon", []) == "news about falcon"
    assert "Fjord" not in settings.background()


def test_asking_for_a_locked_document_is_noted_but_not_answered(monkeypatch):
    noted: list[tuple] = []
    locked = {"chunk_id": "b", "doc_id": "board", "container_id": "board", "label": "restricted", "text": "SECRET plan"}
    monkeypatch.setattr(app.store, "rows", lambda *a: [{"container_id": "board"}, {"container_id": "all"}])
    monkeypatch.setattr(app.store, "search", lambda q, v, containers, n: [locked] if "board" in containers else [])
    monkeypatch.setattr(app.store, "note_attempt", lambda *a: noted.append(a))
    monkeypatch.setattr(app.embed, "query", lambda text: "[0]")
    monkeypatch.setattr(app.embed, "scores", lambda q, texts: [6.0 if "SECRET" in t else -11.0 for t in texts])
    t = app.Trace("anna", "web", "what is the plan")
    assert app.note_attempt("what is the plan", ["all"], None, t) == [{"doc_id": "board", "container": "board"}]
    assert noted == [("anna", "web", "what is the plan", [{"doc_id": "board", "container": "board"}])]
    assert app.note_attempt("what is the plan", ["all", "board"], None, t) == [] and len(noted) == 1


@pytest.mark.parametrize("exists", [True, False])
def test_a_refusal_is_the_same_whether_or_not_the_document_exists(monkeypatch, exists):
    monkeypatch.setattr(app.store, "save_trace", lambda data: None)
    monkeypatch.setattr(app.store, "record", lambda *a, **k: None)
    monkeypatch.setattr(app.store, "recent", lambda *a: [])
    monkeypatch.setattr(app.permissions, "containers", lambda person: [])
    monkeypatch.setattr(app.embed, "query", lambda text: "[0]")
    monkeypatch.setattr(app.store, "search", lambda *a: [])
    monkeypatch.setattr(app, "note_attempt", lambda *a: [{"doc_id": "board", "container": "x"}] if exists else [])
    out = app.answer(app.Question(question="what is the plan"), Caller("anna", "agent"))
    assert out["answer"] == app.NO_ACCESS and "blocked" not in out and "suggestions" not in out
    monkeypatch.setattr(app.store, "recent", lambda *a: [{"outcome": "refused"}] * 2)
    assert app.answer(app.Question(question="what is the plan"), Caller("anna", "agent"))["answer"] == app.REPEATED
    assert app.answer(app.Question(question="what is the plan"), Caller("demo-staff", "agent"))["answer"] == app.NO_ACCESS  # a rehearsed demo


def test_why_is_answered_from_the_record(monkeypatch):
    past = {"question": "acquisation plans", "open": ["who to ask"], "steps": [
        {"step": "understand", "question": "Are there accusation plans?"}, {"step": "search", "chunks": [{"id": "demo:board/plan#0"}]}]}
    monkeypatch.setattr(app.store, "recent", lambda *a: [past])
    monkeypatch.setattr(app.permissions, "containers", lambda person: ["x"])
    monkeypatch.setattr(app.store, "readable", lambda ids, containers: set(ids))
    text = app.explain(app.Trace("anna", "web", "why"), {"acquisation plans"})
    assert all(x in text for x in ("acquisation plans", "Are there accusation plans?", "plan", "Left open: who to ask"))
    assert "acquisation" not in app.explain(app.Trace("anna", "web", "why"), {"another chat"})
    monkeypatch.setattr(app.store, "readable", lambda ids, containers: set())  # the right has ended since
    assert "Documents I used" not in app.explain(app.Trace("anna", "web", "why"), {"acquisation plans"})


def test_a_name_that_begins_like_a_typed_word_was_not_typed():
    assert not web.known("weather in Canterbury", "can you tell me the weather there")
    assert not web.known("Carlisle", "car") and not web.known("Marseille", "mar")
    assert web.known("managed holidays organisation", "manage holiday org")


def test_no_question_keeps_the_patterns_busy():
    start = time.perf_counter()
    assert app.Question(question="1" + " " * 3990 + "in usd").question == "1 in usd"
    assert app.Question(question="a \n\n b").question == "a\nb"
    for text in ("111 " * 990 + "in usd", "9" * 3990 + " eur in usd", ", how" * 790, "is abc," * 570, "is abc?" * 570):
        money.wanted(text, "", "")
        web.lost(text, text)
        web.parts(text)
    assert time.perf_counter() - start < 5


@pytest.mark.parametrize("text, points", [("what is the traffic there tomorrow", True), ("best time to visit them", True),
                                          ("is there a train strike", False), ("minimum wage in france", False)])
def test_words_that_point_elsewhere(text, points):
    assert bool(web.POINTS.search(text)) == points


def test_a_name_from_a_document_is_offered_but_not_sent(monkeypatch):
    sent: list[str] = []
    chunk = {"chunk_id": "s", "doc_id": "site", "container_id": "b", "label": "restricted", "text": "The new site is Aldburg."}
    for name in ("save_trace", "record", "note_attempt"):
        monkeypatch.setattr(app.store, name, lambda *a, **k: None)
    monkeypatch.setattr(app.store, "rows", lambda *a: [])
    monkeypatch.setattr(app.permissions, "containers", lambda person: ["b"])
    monkeypatch.setattr(app.embed, "query", lambda text: "[0]")
    monkeypatch.setattr(app.embed, "scores", lambda q, texts: [1.0 for _ in texts])
    monkeypatch.setattr(app.store, "search", lambda *a: [chunk])
    monkeypatch.setattr(app.web, "search_all", lambda queries: sent.extend(queries) or [])
    monkeypatch.setattr(app.models, "route", lambda label: app.models.Model("u", "m"))
    monkeypatch.setattr(app.models, "understand", lambda m, q, earlier: "what is the traffic in Aldburg tomorrow")
    monkeypatch.setattr(app.models, "ask", lambda m, q, s: "NO_ANSWER")
    monkeypatch.setattr(app.models, "searches", lambda *a: ["traffic Aldburg"])
    monkeypatch.setattr(app.models, "named", lambda m, questions, text: ["Aldburg traffic tomorrow"])
    history = [{"question": "where is our new site", "web": False, "answer": "It is Aldburg."}]
    out = app.answer(app.Question(question="what is the traffic there tomorrow", web=True, history=history), Caller("anna", "agent"))
    assert sent == [] and out["answer"] == app.KEPT_IN and out["suggestions"] == ["Aldburg traffic tomorrow"]


def test_searches_are_about_the_companys_own_country(monkeypatch):
    monkeypatch.setattr(settings, "current", settings.Settings())
    typed = "compare against national law, should they give us more"
    assert web.at_home("UK holiday pay law 2026", typed) == "holiday pay law 2026 Germany"
    assert web.at_home("German holiday law", typed) == "German holiday law"
    assert web.at_home("minimum wage 2026", "minimum wage in france") == "minimum wage 2026"  # the person named a country
    assert web.at_home("legal holidays Austria UK", "and compared to austria", "is that legal in the uk") == "legal holidays Austria"
    assert web.at_home("sick leave UK", "and sick leave", "is that legal in the uk") == "sick leave UK"
    assert web.at_home("protect sofa from cats", typed) == "protect sofa from cats"


def test_check_online_means_the_question_before_if_that_one_could_go_out(monkeypatch):
    shown: list[str] = []
    monkeypatch.setattr(app.store, "save_trace", lambda data: None)
    monkeypatch.setattr(app.store, "record", lambda *a, **k: None)
    monkeypatch.setattr(app.permissions, "containers", lambda person: [])
    monkeypatch.setattr(app.embed, "query", lambda text: "[0]")
    monkeypatch.setattr(app.store, "search", lambda *a: [])
    monkeypatch.setattr(app.web, "search", lambda q: shown.append(q) or [])
    monkeypatch.setattr(app.models, "route", lambda label: app.models.Model("u", "m"))
    monkeypatch.setattr(app.models, "understand", lambda m, q, earlier: q)
    monkeypatch.setattr(app.models, "searches", lambda m, part, message, earlier: [part])
    monkeypatch.setattr(app.models, "suggest", lambda *a: [])
    for allowed, expected in ((True, ["minimum wage in france"]), (False, [])):
        shown.clear()
        history = [{"question": "minimum wage in france", "web": allowed}]
        app.answer(app.Question(question="check online ?", web=True, history=history), Caller("anna", "agent"))
        assert shown == expected


def test_a_clearer_wording_leaves_without_words_from_a_document():
    typed, part = "compare this offer against national law", "Is it legal to offer 30 days of paid holiday under national law?"
    out = web.cleared(part, typed, ["what is the holiday policy"])
    assert out and "holiday" in out and "30" not in out and "paid" not in out
    assert web.cleared("what is the traffic in Aldburg tomorrow", "what is the traffic there tomorrow", []) is None


def test_source_numbers_are_not_shown():
    assert app.models.plain("Source 1 states that every employee has 30 days, while Source 9 notes that the law asks for 20 (source 9).") \
        == "Every employee has 30 days, while the law asks for 20."
    assert app.models.plain("According to source 1, it is on sale.") == app.models.plain("The sources state that it is on sale.") == "It is on sale."
    assert app.models.plain("The sources do not say when.") == "The sources do not say when."
    assert app.models.plain("Our source 5 is the river.") == "Our source 5 is the river."


def test_the_forecast_for_the_day_that_was_asked():
    page = [("(public web page, not about this company: https://open-meteo.com/) Open-Meteo forecast, Munich: Weather in Munich (DE). Now: 8 °C, rain. "
            "Today, Friday 25 December: 6 to 8 °C, rain. Dry. Tomorrow, Saturday 26 December: 6 to 9 °C, fog. Dry. The day after, Sunday 27 December: 2 °C, fog. Dry.")]
    assert web.forecast_for("weather in Munich tomorrow", page) == "Weather in Munich (DE). Tomorrow, Saturday 26 December: 6 to 9 °C, fog. Dry."
    assert "Now: 8" in web.forecast_for("weather today", page) and "Tomorrow" not in web.forecast_for("weather today", page)
    assert web.forecast_for("weather today", ["(public web page: https://x.org) Weather in general"]) == ""


def test_a_long_way_to_say_nothing_counts_as_no_answer():
    desk = ["Home office: everyone receives 600 EUR for a desk and chair."]
    none = app.models.no_answer
    assert none("The provided source states that everyone receives a 600 EUR budget, but it does not specify the offer.", "How much does Halcyon offer for the studio?", desk)
    assert none("The provided sources do not state what the founders want. Source 1 only specifies the equipment.", "What do the founders want for the studio?", desk)
    # a part of the answer is worth having
    assert not none("You get 600 EUR for a desk, but the policy does not mention a lamp.", "What do I get for my home office in Hamburg, a desk?", [*desk, "Hamburg office"])
    assert not none("The sources do not state a date, but the budget is 600 EUR.", "what is the budget and when", desk)
    assert not none("Everyone receives 600 EUR.", "What does Halcyon pay?", desk)


@pytest.fixture
def words(monkeypatch):
    monkeypatch.setattr(app.embed, "common_words", lambda: {
        "studio", "price", "value", "wage", "minimum", "law", "public", "holiday", "latest", "news", "weather", "tomorrow", "fjord", "titan",
        "munich", "exchange", "rate", "analytics", "offer", "company", "deal"})
    monkeypatch.setattr(settings, "current", settings.Settings())


def test_names_are_found_by_how_they_look(words):
    assert web.names(["Halcyon studio price"], "how much does halcyon offer", []) == ["Halcyon"]
    assert web.names(["nordwind deal value"], "nordwind deal value", []) == ["nordwind"]
    assert web.names(["latest news Fjord Analytics"], "latest news about Fjord Analytics", []) == ["Fjord Analytics"]
    assert web.names(["titan price"], "what is the price of Titan", []) == ["titan"]  # an ordinary word, typed as a name
    assert web.names(["Halcyon studio price"], "halcyon", ["halcyon"]) == []  # agreed to
    assert web.names(["minimum wage Germany 2026", "public holidays Hamburg", "EUR to USD exchange rate", "Minimum wage France"], "WAGES IN FRANCE", []) == []
    assert web.names(["weather in Munich tomorrow"], "weather in Munich tomorrow", [], places=True) == []
    assert web.names(["weather in Nordwind"], "weather in Nordwind", [], places=True) == ["Nordwind"]


def test_a_name_is_not_sent_before_the_person_agrees(monkeypatch, words):
    shown: list[str] = []
    monkeypatch.setattr(app.store, "save_trace", lambda data: None)
    monkeypatch.setattr(app.store, "record", lambda *a, **k: None)
    monkeypatch.setattr(app.permissions, "containers", lambda person: [])
    monkeypatch.setattr(app.embed, "query", lambda text: "[0]")
    monkeypatch.setattr(app.store, "search", lambda *a: [])
    monkeypatch.setattr(app.web, "search", lambda q: shown.append(q) or [])
    monkeypatch.setattr(app.models, "route", lambda label: app.models.Model("u", "m"))
    monkeypatch.setattr(app.models, "understand", lambda m, q, earlier: q)
    monkeypatch.setattr(app.models, "searches", lambda m, part, message, earlier: ["Halcyon studio price"])
    monkeypatch.setattr(app.models, "suggest", lambda *a: [])
    asked = {"question": "what is the price of the halcyon studio", "web": True}
    out = app.answer(app.Question(**asked), Caller("anna", "agent"))
    assert shown == [] and out["answer"] == app.ASK_NAME
    assert out["confirm"] == {"names": ["Halcyon"], "searches": ["Halcyon studio price"]}
    out = app.answer(app.Question(**asked, names_ok=["Halcyon"]), Caller("anna", "agent"))
    assert shown == ["Halcyon studio price"] and "confirm" not in out


def test_amounts_and_conversion(monkeypatch):
    monkeypatch.setattr(money.fetch, "get", lambda url, kinds: "<Cube time='2026-12-24'><Cube currency='USD' rate='1.0695'/><Cube currency='GBP' rate='0.83718'/></Cube>")
    assert [money.number(x) for x in ("240,000", "4.5", "4,5", "1.250.000,50", "52")] == [240000, 4.5, 4.5, 1250000.5, 52]
    cost = "The delay costs 1.8 million EUR."
    found, target = money.wanted("ok convert it to usd and i need current value to be used on conversion", "What does the Emberfall delay cost?", cost)
    assert target == "USD" and money.convert(found, target).startswith("1.8 million EUR is about 1.93 million USD.\nRate: 1 EUR = 1.0695 USD")
    assert money.wanted("How do people convert EUR to USD for the Emberfall delay cost?", "What does the Emberfall delay cost?", cost)
    assert money.wanted("what is 500 pounds in euros", "", "") == ([money.Amount("500 pounds", 500, "GBP")], "EUR")
    for typed in ("what is the latest EUR to USD exchange rate", "how much is the deal", "can you come to the office", "who travels to Poland"):
        assert money.wanted(typed, "What is the Nordwind deal worth?", "We work with 12 people.") is None
    with pytest.raises(Unavailable):
        money.convert([money.Amount("1 INR", 1, "INR")], "USD")


def test_a_conversion_sends_nothing_but_the_request_for_the_rates(monkeypatch):
    monkeypatch.setattr(app.store, "save_trace", lambda data: None)
    monkeypatch.setattr(app.store, "record", lambda *a, **k: None)
    monkeypatch.setattr(app.web, "search", lambda q: pytest.fail("searched"))
    fetched: list[str] = []
    monkeypatch.setattr(money.fetch, "get", lambda url, kinds: fetched.append(url) or "<Cube time='2026-12-24'><Cube currency='USD' rate='1.0695'/></Cube>")
    history = [{"question": "What does the delay cost?", "answer": "It costs 1.8 million EUR.", "web": False}]
    asked = {"question": "convert it to usd", "history": history}
    assert app.answer(app.Question(**asked), Caller("anna", "agent"))["answer"] == app.NEED_RATE and not fetched
    out = app.answer(app.Question(**asked, web=True), Caller("anna", "agent"))
    assert "1.93 million USD" in out["answer"] and fetched == [money.RATES]


def test_a_name_from_a_document_is_no_spelling_correction(monkeypatch):
    monkeypatch.setattr(app.embed, "common_words", lambda: frozenset({"wafer", "supplier", "fails", "price", "increase", "minimum", "wage", "ford", "fjord"}))
    typed = "What happens if the wafer supplier fails? how does this increase affect the price"
    assert not web.known("Iberwafer price increase", typed)  # found by a user on 25 December: it went to web search
    assert not web.known("fjord", "ford price")  # both exist, so nobody mistyped
    assert web.known("minimum wage", "whats the minimun wage")
    assert web.allowed(["Iberwafer price increase"], typed, [typed]) == []


def test_a_new_topic_is_not_mixed_with_the_question_before(monkeypatch):
    monkeypatch.setattr(app.embed, "common_words", lambda: frozenset({"wafer", "supplier", "fails", "finances", "data", "days", "holiday"}))
    typed, before = "get me all the data on finances that you have", ["What happens if the wafer supplier fails?"]
    assert web.understood("What happens if the wafer supplier fails, and how does this increase affect the finances?", typed, before) == typed
    assert web.understood("What data on finances do you have?", typed, before) != typed
    assert web.understood("What happens if the supplier fails?", "and what if it fails then", before) == "What happens if the supplier fails?"


@pytest.mark.parametrize("typed, clear", [
    ("When does the late shift start?", True), ("What is the Nordwind deal worth?", True), ("How many people work in Freiberg?", True),
    ("which suplier did we choose?", False), ("How long is the warranty?", False), ("What is the nordwind deal worth?", False),  # unknown words: a mistake, a rare word, a name
    ("omg my train was late, who runs the onboarding?", False), ("Who runs onboarding? And what does it cost?", False),
    ("can you?", False), ("WHAT IS THE DEAL WORTH?", False), ("salary budget", False), ("", False)])
def test_only_a_plain_question_skips_the_rewrite(typed, clear):
    assert web.clear(typed) is clear


def test_a_clear_question_still_needs_the_one_before(monkeypatch):
    asked = []
    monkeypatch.setattr(app.models, "route", lambda label: app.models.Model("u", "m"))
    monkeypatch.setattr(app.models, "understand", lambda m, q, earlier: asked.append(q) or q)
    question = "When does the contract end?"
    assert app.understand(app.Question(question=question))[0] == question and asked == []
    app.understand(app.Question(question=question, history=[{"question": "who cleans the office"}]))
    assert asked == [question]


@pytest.fixture
def gateway(monkeypatch):
    """The answer path with one document and models that note what they are given."""
    seen: dict = {"asked": [], "searched": [], "topics": [], "steps": [], "say": "NO_ANSWER"}
    chunk = {"chunk_id": "d", "doc_id": "d", "container_id": "x", "label": "internal", "text": "The expense limit for hotels is 150 EUR."}
    monkeypatch.setattr(app.store, "save_trace", seen["steps"].append)
    for name in ("record", "note_attempt"):
        monkeypatch.setattr(app.store, name, lambda *a, **k: None)
    monkeypatch.setattr(app.store, "rows", lambda *a: [])
    monkeypatch.setattr(app.store, "recent", lambda *a: [])
    monkeypatch.setattr(app.store, "search", lambda *a: [chunk])
    monkeypatch.setattr(app.store, "pieces", lambda *a: [chunk])
    monkeypatch.setattr(app.permissions, "containers", lambda person: ["x"])
    monkeypatch.setattr(app.embed, "query", lambda text: "[0]")
    monkeypatch.setattr(app.embed, "scores", lambda q, texts: [1.0] * len(texts))
    monkeypatch.setattr(app.web, "search_all", lambda queries: seen["searched"].extend(queries) or [])
    monkeypatch.setattr(app.models, "route", lambda label: app.models.Model("u", "external" if label in ("public", "internal") else "local"))
    monkeypatch.setattr(app.models, "understand", lambda m, q, earlier: q)
    monkeypatch.setattr(app.models, "searches", lambda m, part, message, earlier: [part])
    monkeypatch.setattr(app.models, "ask", lambda m, q, s: seen["asked"].append((m.name, q)) or seen["say"])
    monkeypatch.setattr(app.models, "suggest", lambda m, message, earlier, web, topics: seen["topics"].append(topics) or [])
    return seen


def test_the_meaning_of_a_company_word_stays_with_the_local_model(monkeypatch, gateway):
    monkeypatch.setattr(settings, "current", settings.Settings(words="Falcon = purchase of Fjord"))
    asked = "Who is the head of the Falcon project? Where is the Falcon office in Hamburg?"
    out = app.answer(app.Question(question=asked), Caller("anna", "agent"))
    assert gateway["asked"] == [("local", "Who is the head of the Falcon (purchase of Fjord) project"), ("local", "Where is the Falcon (purchase of Fjord) office in Hamburg")]
    gateway["say"] = "Mia."
    out = app.answer(app.Question(question=asked), Caller("anna", "agent"))
    assert out["understood"] == asked and "Fjord" not in str(out) + str(gateway["steps"])
    app.answer(app.Question(question="Who runs the canteen?"), Caller("anna", "agent"))
    assert gateway["asked"][-1][0] == "external"  # nothing was added


@pytest.mark.parametrize("on", [True, False])
def test_suggestions_that_may_be_searched_hold_no_document_text(gateway, on):
    app.answer(app.Question(question="how much is the wage here", web=on), Caller("anna", "agent"), identity=(Caller("anna", "agent"), frozenset({"admin"})))
    assert gateway["topics"] and all(bool(t) is not on for t in gateway["topics"])


def test_a_question_beside_a_conversion_is_answered_too(monkeypatch, gateway):
    monkeypatch.setattr(money, "rates", lambda: ("2026-12-24", {"EUR": 1.0, "USD": 1.25}))
    gateway["say"] = "150 EUR."
    out = app.answer(app.Question(question="Convert 500 USD to EUR and what is the travel limit for hotels?", web=True), Caller("anna", "agent"))
    assert "500 USD is about 400.00 EUR" in out["answer"] and out["answer"].endswith("150 EUR.")
    assert [q for _, q in gateway["asked"]] == ["what is the travel limit for hotels"] and out["web_sources"][0]["url"] == money.RATES
    out = app.answer(app.Question(question="Convert 200 dollars to euros, and tell me who approves expenses over 500 euros", web=True), Caller("anna", "agent"))
    assert "160.00 EUR" in out["answer"] and gateway["asked"].pop()[1] == "tell me who approves expenses over 500 euros"
    history = [{"question": "What does the tool cost?", "answer": "It costs 7 GBP."}]
    for before in ([], history):  # the amount and the question about it belong together
        out = app.answer(app.Question(question="I have 500 dollars; how much is that in euros?", web=True, history=before), Caller("anna", "agent"))
        assert "500 dollars is about 400.00 EUR" in out["answer"] and len(gateway["asked"]) == 1


def test_ordinary_questions_are_no_conversions():
    two = money.wanted("How much is 200 dollars in euros? Who approves expenses over 500 pounds?", "", "")
    assert two and [x.currency for x in two[0]] == ["USD"]
    answer = "The tool costs 4,000 USD a year."
    for typed in ("My budget is 2,000 EUR, how do I get approval to try the new tool?", "Can we ask them to try it for a month?",
                  "Do invoices over 10,000 USD have to be in EUR?", "Which invoices over 10,000 USD have to be in EUR?", "Was that contract signed in euros?"):
        assert money.wanted(typed, "What does the tool cost?", answer) is None, typed
    for typed, value, target in (("in 2025 500 dollars to EUR", 500, "EUR"), ("1 500 000 USD in TRY", 1500000, "TRY"), ("how much is that in euros?", 4000, "EUR"),
                                 ("what would 500 dollars be in euros", 500, "EUR"), ("can you give me the price in pounds, please", 4000, "GBP")):
        found, to = money.wanted(typed, "What is the price?", answer)
        assert ([a.value for a in found], to) == ([value], target), typed


def test_asking_others_is_not_about_this_chat():
    for typed in ("What discount did Acme get when we asked for a better price?", "Who signed the offer that we asked legal to check?",
                  "What was the last question in the customer survey?"):
        assert web.about_chat(typed) == (typed, "")
    for typed in ("I asked you that already", "i asked the same question twice", "what was my last question", "the last answer was wrong", "i just asked"):
        assert web.about_chat(typed)[0] == "", typed


def test_the_documents_are_asked_first_about_the_latest_rule(gateway):
    gateway["say"] = "150 EUR."
    who = Caller("anna", "agent")
    assert app.answer(app.Question(question="What is the latest expense limit for hotels?", web=True), who)["answer"] == "150 EUR." and not gateway["searched"]
    for typed in ("search online for the expense limit for hotels", "is the expense limit for hotels typical in the industry",
                  "how does the expense limit compare to google", "latest news about apple"):
        assert web.not_in_documents(typed, ["The expense limit for hotels is 150 EUR."]), typed
    for typed in ("What is our expense limit in Berlin versus Munich?", "What is the expense limit for hotels versus flights?"):
        assert not web.not_in_documents(typed, ["The expense limit for hotels in Berlin is 150 EUR."]), typed
    assert not web.not_in_documents("Who approves stock options?", ["Stock options: the board approves."])


def test_no_question_of_a_message_is_dropped():
    assert web.parts("What is our VPN policy? Who approves? Where do I sign it?") == ["What is our VPN policy", "Who approves", "Where do I sign it"]
    assert web.parts("How long is the notice period? And why?") == ["How long is the notice period", "why"]
    asked = [f"What is item {n}" for n in range(12)]
    assert web.parts("? ".join(asked[:5])) == asked[:5]
    assert len(web.parts("? ".join(asked))) == web.MOST and asked[11] in web.parts("? ".join(asked))[-1]
    for whole in ("Which offices in Berlin, Hamburg, and Munich allow dogs?", "how and why did the deal fail", "What is the rent in Hamburg? And Berlin?"):
        assert web.parts(whole) == [whole]
    assert web.before(["What is our VPN policy", "Who approves", "Where do I sign it"], 2) == "What is our VPN policy"


def test_a_rewrite_that_lost_a_question_is_ignored():
    typed = "how many vacaton days do i get and who approves my travel costs"
    assert web.understood("How many vacation days do I get?", typed, []) == typed
    whole = "How many vacation days do I get and who approves my travel costs?"
    assert web.understood(whole, typed, []) == whole


def test_a_no_that_a_text_states_is_an_answer():
    none, policy = app.models.no_answer, ["Expenses: the policy does not cover private subscriptions."]
    assert not none("No. The policy does not cover private subscriptions.", "Can I expense private subscriptions?", policy)
    # a name that no text has could be in a locked document, so this is refused even if the "no" sounds right
    assert none("No. The policy does not cover private subscriptions.", "Can I expense Netflix?", policy)
    assert none("No. The Falk contract does not cover hotels.", "Does the Falk contract cover hotels?", ["The expense limit does not apply to hotels."])
    # nothing here says so: that must read like every other refusal
    assert none("No. The policy does not cover the studio purchase.", "Is Halcyon buying the studio?", policy)
    assert none("No. The policy does not mention Halcyon.", "Is Halcyon buying the studio?", policy)
    assert none("No, the policy does not cover this.", "Is Halcyon buying the studio?", policy)


def test_a_sales_forecast_is_not_the_weather():
    for typed, weather in (("What is the market forecast for Germany next year?", False), ("sales forecast for France", False),
                           ("forecast for Munich", True), ("weather forecast for the market in Munich", True)):
        assert bool(web.WEATHER.search(typed)) is weather, typed
    assert not web.PLACE.search("weather for Friday") and not web.PLACE.search("weather for next week")
    assert web.PLACE.search("weather for Friday in Munich")[1] == "Munich" and web.PLACE.search("weather in Hamburg friday")[1] == "Hamburg"


def test_the_us_is_not_a_small_word():
    assert web.tidy("US minimum wage 2026") == "US minimum wage 2026" and web.tidy("what is the IT salary trend") == "IT salary trend"
    assert web.tidy("tell us what is it about wages") == "tell us what is it about wages" and web.tidy("us and our salary trend") == "salary trend"


@pytest.mark.parametrize("typed, inside, kept", [
    ("How do I remove coffee stains and who do I tell about a small cut?", "who do I tell", ["cut", "tell"]),
    ("How tall is the Eiffel tower and when does the early shift start?", "early shift", ["shift", "early"]),
    ("when does the early shift start, how tall is the Eiffel tower", "early shift", ["shift", "early"])])
def test_the_words_of_the_other_question_stay_inside(monkeypatch, gateway, typed, inside, kept):
    planned: list[str] = []
    page = {"url": "https://example.org", "title": "t", "snippet": "public fact"}
    monkeypatch.setattr(app.web.fetch, "read_all", lambda urls: {})
    monkeypatch.setattr(app.web, "search_all", lambda queries: gateway["searched"].extend(queries) or [page])
    monkeypatch.setattr(app.models, "searches", lambda m, part, message, earlier: planned.extend([part, message, *earlier]) or [part])
    monkeypatch.setattr(app.models, "ask", lambda m, q, s: "From the document." if inside in q else gateway["asked"].append(q) or "NO_ANSWER")
    out = app.answer(app.Question(question=typed, web=True, names_ok=["Eiffel"]), Caller("anna", "agent"))
    assert "From the document." in out["answer"] and planned and gateway["searched"]
    assert not any(w in text.lower() for w in kept for text in [*planned, *gateway["searched"], *gateway["asked"]])


def test_a_part_goes_out_with_its_own_words_only():
    typed = "how do i remove cofee stains and who do i tell about a small cut"
    question = "How do I remove coffee stains and who do I tell about a small cut?"
    assert web.typed_for("How do I remove coffee stains", question, typed) == "how do i remove cofee stains"
    assert web.typed_for("What is it", "What is it?", "my boss yelled, what is it") == "my boss yelled, what is it"
    asked = ["how much is our Nordwind deal worth", "how does it compare to the market"]
    assert web.query_for(asked, 1) == asked[1]  # what it points back to is about the company
    assert web.query_for(["who built the Eiffel tower", "how tall is it"], 1) == "who built the Eiffel tower how tall is it"


def test_a_question_of_its_own_keeps_its_topic(monkeypatch):
    monkeypatch.setattr(app.embed, "common_words", lambda: set(re.findall(r"\w+", "late night shift end emergency number claiming travel costs what when how much does the parking cost office exact amount deal time early vacation days get")))
    nights, costs = ["How is the night shift paid?", "Night work is paid 25% more."], ["Who approves my travel costs?"]
    for typed, wrong, before in (("When does the late shift end?", "When does the night shift end?", nights),
                                 ("When does the late shift end?", "When does the late night shift end?", nights),
                                 ("What is the emergency number?", "What is the emergency number for claiming travel costs?", costs)):
        assert web.understood(wrong, typed, before) == typed, wrong
    for typed, right, before in (("when does teh late shfit end", "When does the late shift end?", nights),
                                 ("and for part-timers?", "How is the night shift paid for part-timers?", nights),
                                 ("how much is it?", "How much is the night shift paid?", nights),
                                 ("what about Berlin?", "How is the night shift paid in Berlin?", nights),
                                 ("who approves that?", "Who approves the travel costs?", costs),
                                 ("What is the exact amount?", "What is the exact amount of the Nordwind deal?", ["how much is the Nordwind deal worth"])):
        assert web.understood(right, typed, before) == right, typed


def test_a_comma_is_a_border_only_between_two_questions():
    assert web.parts("when does the early shift start, what is the emergency number, how many people do we have") == [
        "when does the early shift start", "what is the emergency number", "how many people do we have"]
    for whole in ("Tell me, what is the wifi password?", "In Berlin, which offices allow dogs?", "If I am sick, who do I call?", "When the shift ends, who locks the door?",
                  "What is the plan for the office, where the lift is broken?", "Do you know, what the canteen costs?", "What is the policy, which applies to Berlin?"):
        assert web.parts(whole) == [whole]


def test_a_hyphen_makes_no_name(monkeypatch):
    monkeypatch.setattr(app.embed, "common_words", lambda: frozenset({"check", "in", "time", "hotel"}))
    assert web.names(["hotel check-in time"], "hotel check-in time", []) == []
    assert web.names(["halcyon-x price", "Check-In price"], "halcyon-x price for Check-In", []) == ["halcyon-x price", "Check-In price"]
