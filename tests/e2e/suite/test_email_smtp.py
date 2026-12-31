"""The gateway with EMAIL_SEND=smtp, against a mail server that records every attempt."""
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
import stubs
from harness import SMTP, address, agent, final, log_of, smtp_mail, uid, web


def waiting(alice, *to, **more):
    r = agent(alice, "smtp-bot", SMTP).propose(*(to or [address()]), **more)
    assert r.status_code == 201, r.text
    return r.json()["action_id"]


def test_the_mail_that_arrives(alice):
    subject, to = uid("Grüße "), [address(), address()]
    # A line with one dot ends a message in SMTP, so this body tries to start a second one.
    trick = "First\n.\nMAIL FROM:<evil@example.com>\nRCPT TO:<evil@example.com>\nDATA\n\nBcc: evil@example.com\n<b>last</b>"
    a = waiting(alice, *to, subject=subject, body=trick)
    assert not smtp_mail(subject), "sent before anyone approved"
    shown = web(alice, SMTP).get("/v1/actions").json()["actions"][0]["body"]
    web(alice, SMTP).decide(a)
    assert final(web(alice), a) == "sent"
    got, = smtp_mail(subject)
    msg = got["msg"]
    assert got["from"] == "gateway@need2know.example" and sorted(got["to"]) == sorted(to)
    assert "gateway@need2know.example" in msg["From"] and msg["Bcc"] is None
    assert msg["X-AI-Generated"] == "true"
    assert msg.get_content_type() == "text/plain" and not msg.is_multipart()
    assert msg.get_content().replace("\r\n", "\n").strip() == shown.strip(), "the person approved another text"
    assert shown.endswith(trick) and alice in shown and "smtp-bot" in shown
    assert not [m for m in stubs.mail.received if "evil@example.com" in m["to"] + [m["from"]]]


def test_a_persons_own_mail_is_not_marked_as_ai(alice):
    subject, me = uid("own"), web(alice, SMTP)
    me.decide(me.propose(address(), subject=subject, body="From me").json()["action_id"])
    assert smtp_mail(subject)[0]["msg"]["X-AI-Generated"] is None


def test_many_approvals_at_once_send_one_mail(alice):
    subject = uid("once")
    a, me = waiting(alice, subject=subject), web(alice, SMTP)
    with ThreadPoolExecutor(8) as pool:
        codes = sorted(r.status_code for r in pool.map(lambda _: me.decide(a), range(8)))
    assert codes == [200] + [409] * 7
    assert final(me, a) == "sent" and len(smtp_mail(subject)) == 1


@pytest.mark.parametrize("mode", ["reject", "drop"])
def test_a_failed_mail_is_not_tried_again(mode, alice):
    stubs.mail.mode = mode
    subject = uid("fail")
    a, me = waiting(alice, subject=subject), web(alice, SMTP)
    me.decide(a)
    assert final(me, a) == "failed"
    stubs.mail.mode = "ok"
    assert me.decide(a).status_code == 409
    time.sleep(1.5)  # room for a retry that must not come
    assert len(smtp_mail(subject)) == 1 and me.status(a).json()["status"] == "failed"
    assert [n for n, _ in log_of(a)] == ["proposed", "approved", "sending", "failed"]


def test_the_log_says_sending_before_the_mail_leaves(alice, monkeypatch):
    subject, rows = uid("before"), []
    a = waiting(alice, subject=subject)
    original = stubs.Mail.handle_DATA

    async def look_first(self, *args):
        rows.extend(n for n, _ in log_of(a))
        return await original(self, *args)

    monkeypatch.setattr(stubs.Mail, "handle_DATA", look_first)
    web(alice, SMTP).decide(a)
    assert final(web(alice), a) == "sent"
    assert rows == ["proposed", "approved", "sending"]
