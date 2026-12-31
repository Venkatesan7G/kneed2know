"""The decisions about mail, without services. tests/e2e checks the same through the API with real ones."""
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from need2know import app, mail, models
from need2know.auth import WEB_CLIENT, Caller, verify
from need2know.store import digest

SECRET = "s" * 32


def test_no_signed_token_can_pass_for_the_web_page():
    import time

    import jwt
    claims = {"sub": "anna", "act": {"sub": WEB_CLIENT}, "aud": "need2know", "exp": time.time() + 60}
    with pytest.raises(jwt.InvalidTokenError):
        verify(jwt.encode(claims, SECRET, algorithm="HS256"), SECRET)


@pytest.fixture
def as_agent(monkeypatch):
    """An agent with an admin's token. Yields (client, refusals, what it has read)."""
    refused, read = [], []
    monkeypatch.setattr(app.store, "record", lambda *a, refused="", action="": refusals(refused, action))
    monkeypatch.setattr(app.store, "reads", lambda *a: read)

    def refusals(reason, action):
        refused.append(reason or action)
    app.app.dependency_overrides[app.identify] = lambda: (Caller("lena", "helper"), frozenset({"admin", "privileged"}))
    yield TestClient(app.app), refused, read
    app.app.dependency_overrides.clear()


def test_agents_get_no_page_and_no_decision(as_agent):
    http, refused, _ = as_agent
    calls = [http.get("/ui/traces"), http.get("/ui/access"), http.get("/ui/admin/audit"), http.get("/v1/actions"), http.get("/ui/no-such-page"),
             http.post("/v1/actions/x/decision", json={"approve": True})]
    assert [c.status_code for c in calls] == [403] * 6 and refused == ["not_a_person"] * 6


def test_an_agent_that_read_something_cannot_search_the_web(as_agent):
    http, refused, read = as_agent
    read.append({"container_id": "c", "label": "internal"})
    out = http.post("/v1/answer", json={"question": "weather in Lisbon", "web": True})
    assert out.status_code == 403 and out.json()["error"] == "not_allowed" and refused == ["web_after_reading"]


def test_what_was_read_before_keeps_the_question_at_home():
    env = {"EXTERNAL_MODEL_URL": "e", "EXTERNAL_MODEL": "e", "LOCAL_MODEL_URL": "l", "LOCAL_MODEL": "l"}
    for before, name in ((["internal"], "e"), (["restricted"], "l"), (["wall:deal"], "l")):
        assert models.route(models.strictest(["public", *before]), env).name == name


@pytest.mark.parametrize("bad", [
    {"to": []}, {"to": ["a@b.example"] * 11}, {"to": ["a"]}, {"to": ["A <a@b.example>"]}, {"to": ["a@b.example\n"]}, {"to": ["a@b.example,c@d.example"]},
    {"to": ["a%evil.example@b.example"]}, {"to": ["\u0430@b.example"]}, {"subject": "x\nBcc: c@d.example"}, {"subject": "x\rBcc: c"}, {"subject": ""},
    {"body": "\u202egnp"}, {"body": "x\u200by"}, {"body": "pay\u200dnow"}, {"subject": "pay\u3164now"}, {"body": "a\u2800"}, {"body": "a\ufe0fb"}, {"body": "\u034f"}, {"body": "a\u200cb"},
    {"body": "👩\u200dx"}, {"body": "❤\ufe0f\ufe0f"}, {"body": "x\x07"}, {"body": "x\ry"}, {"bcc": ["c@d.example"]}])
def test_bad_mail_is_refused(bad):
    with pytest.raises(ValidationError):
        mail.Proposal(**{"to": ["a@b.example"], "subject": "s", "body": "b", **bad})


def test_ordinary_mail_is_fine():
    p = mail.Proposal(to=["Anna.B+x@B.example"], subject="Grüße 👩🏽‍💻 ❤️ 1️⃣ ❤️‍🔥", body="Line\r\n\tzwei")
    assert p.to == ["anna.b+x@b.example"] and p.body == "Line\n\tzwei"


def test_a_name_cannot_break_or_turn_the_line_at_the_top():
    assert mail.plain_name("an\nna\u202e\u200b\u3164 B") == "anna B"


def test_real_sending_needs_the_whole_switch():
    mail.check_settings({})
    mail.check_settings({"EMAIL_SEND": "smtp", "SMTP_URL": "smtps://h", "EMAIL_FROM": "a@b.example"})
    for env in ({"EMAIL_SEND": "true"}, {"EMAIL_SEND": "smtp"}, {"EMAIL_SEND": "smtp", "SMTP_URL": "h:25", "EMAIL_FROM": "x"}):
        with pytest.raises(RuntimeError):
            mail.check_settings(env)


def test_the_hash_covers_the_action_and_leaves_old_rows_alone():
    row = {"request_id": "1", "person": "a", "agent": "b", "chunk_ids": [], "label": "", "model_version": "m", "created_at": "t", "prev_hash": ""}
    assert digest(row) == digest({**row, "refused": "", "action": ""})
    assert len({digest(row), digest({**row, "action": "x"}), digest({**row, "refused": "x"})}) == 3
