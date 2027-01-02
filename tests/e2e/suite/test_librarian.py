"""The librarian opens whole documents and goes back to those behind earlier answers. Both only within the rights of this moment."""
import time
from datetime import UTC, datetime, timedelta

import stubs
from harness import admin, grant, new_doc, uid, web


def heard(word):
    return [t for t in [*stubs.local, *stubs.external] if word in t]


def piece(doc_id, n, container, text):
    admin("POST", "/admin/chunks", {"chunk_id": f"{doc_id}#{n}", "doc_id": doc_id, "container_id": container, "source_type": "slack", "label": "internal",
                                    "created_at": (datetime.now(UTC) - timedelta(days=1)).isoformat(), "text": text})


def test_a_locked_piece_of_an_open_document_stays_closed(alice, bob):
    """Same document, two containers: opening it must not bring the piece from the other one."""
    open_, locked = new_doc("internal", [alice]), new_doc("internal", [bob])
    doc_id, secret, topic = uid("doc-"), uid("canary"), uid("topic")
    piece(doc_id, 0, open_.container, f"Notes on project {topic}. It starts in May.")
    piece(doc_id, 1, locked.container, f"More notes on project {topic}. The price is {secret}.")
    ask = f"What is the price of project {topic}?"
    r = web(alice).ask(ask)
    assert topic in r.text and r.json()["sources"] and secret not in r.text and not heard(secret)
    grant(bob, open_)
    web(bob).ask(ask)
    assert heard(secret), "nobody gets the second piece, so this proves nothing"


def test_a_follow_up_has_the_rights_of_now(alice):
    doc = new_doc("internal")
    grant(alice, doc, seconds=6)
    first = f"What is the vault code of {doc.topic}?"
    assert web(alice).ask(first).json()["sources"] and heard(doc.canary)
    time.sleep(7)
    before = len(heard(doc.canary))
    r = web(alice).ask("and who owns it", history=[{"question": first, "answer": "It is a code."}])
    assert r.status_code == 200 and doc.canary not in r.text and len(heard(doc.canary)) == before


def test_a_name_only_a_locked_document_has_reads_like_an_invented_one(alice, bob):
    """The model always answers with the texts it got, so only the code can refuse here."""
    topic = uid("topic")
    open_, locked = new_doc("internal", [alice, bob]), new_doc("internal", [bob])
    piece(uid("doc-"), 0, open_.container, f"The pilot {topic} is described here. Prices are agreed in May.")
    piece(uid("doc-"), 0, locked.container, f"The pilot {topic} with Kwellbridge costs 5 EUR.")
    asked = [f"What does the pilot {topic} with {name} cost?" for name in ("Kwellbridge", "Vantorsel")]
    real, invented = (web(alice).ask(q).json() for q in asked)
    same = ("answer", "sources", "label", "model", "ai_generated", "suggestions")
    assert {k: real.get(k) for k in same} == {k: invented.get(k) for k in same} and not real["sources"]
    assert "5 EUR" in web(bob).ask(asked[0]).text, "nobody gets an answer, so this proves nothing"
