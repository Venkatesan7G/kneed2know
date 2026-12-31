"""The one action: e-mail. An agent proposes, a person approves, and code decides who may receive it (docs/API.md)."""
import hashlib
import json
import logging
import os
import re
import smtplib
import ssl
import unicodedata
import uuid
from email.message import EmailMessage
from email.utils import formatdate
from typing import Annotated
from urllib.parse import parse_qs, unquote, urlsplit

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from psycopg.types.json import Jsonb
from pydantic import AfterValidator, ConfigDict, Field

from need2know import settings
from need2know.auth import Caller, is_person

WAITING = 20  # proposals per person; more would only teach people to click yes
NOBODY = "\0nobody"  # no person can be called that: names with a NUL are refused
AT_ONCE = 20  # pre-approved mails per person and hour: nobody looks at them, so a fooled agent must run dry
Address = Annotated[str, Field(max_length=254, pattern=r"^[A-Za-z0-9_+-][A-Za-z0-9._+-]{0,63}@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$"),
                    AfterValidator(str.lower)]


# Unicode's Default_Ignorable_Code_Point, and the blank braille cell: they show as nothing, whatever their category says
UNSEEN = re.compile("[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b-\u200f\u202a-\u202e\u2060-\u206f\u2800\u3164"
                    "\ufe00-\ufe0f\ufeff\uffa0\ufff0-\ufff8\U0001bca0-\U0001bca3\U0001d173-\U0001d17a\U000e0000-\U000e0fff]")


def in_emoji(text: str, i: int) -> bool:
    """A joiner or variation mark that is a part of an emoji, as in a heart or a family."""
    before, after = text[i - 1:i], text[i + 1:i + 2]
    pictures = bool(before) and (unicodedata.category(before) in ("So", "Sk") or before == "\ufe0f")
    if text[i] == "\ufe0f":
        return after == "\u20e3" or (pictures and before != "\ufe0f")
    return text[i] == "\u200d" and pictures and bool(after) and unicodedata.category(after) == "So"


def visible(text: str) -> str:
    """What the person approves must be what is sent, so nothing in it may be invisible or turn the text around."""
    text = text.replace("\r\n", "\n")
    for i, c in enumerate(text):
        hidden = UNSEEN.match(c) or unicodedata.category(c) in ("Cc", "Cf", "Co", "Cn", "Zl", "Zp")
        if hidden and c not in "\n\t" and not in_emoji(text, i):
            raise ValueError("control characters and invisible marks are not allowed")
    return text


def plain_name(name: str) -> str:
    """A name out of a token, for the line at the top. It must not break or turn that line."""
    return UNSEEN.sub("", "".join(c for c in name if c.isprintable()))[:150]


def one_line(text: str) -> str:
    if "\n" in text or "\t" in text:
        raise ValueError("one line only")
    return text


class Strict(settings.Input):
    model_config = ConfigDict(extra="forbid")


class Proposal(Strict):
    to: list[Address] = Field(min_length=1, max_length=10)
    subject: Annotated[str, Field(min_length=1, max_length=200), AfterValidator(visible), AfterValidator(one_line)]
    body: Annotated[str, Field(min_length=1, max_length=10_000), AfterValidator(visible)]


class Decision(Strict):
    approve: bool = Field(strict=True)


class Known(Strict):
    address: Address
    person: str | None = Field(None, min_length=1, max_length=150)
    preapproved: bool = Field(False, strict=True)


class Gone(Strict):
    address: Address


def check_settings(env=os.environ) -> None:
    """A typing mistake must not decide whether mail leaves the company, so it stops the start."""
    if env.get("EMAIL_SEND", "") not in ("", "inbox", "smtp"):
        raise RuntimeError("EMAIL_SEND is smtp, inbox or not set")
    if env.get("EMAIL_SEND") == "smtp" and not (urlsplit(env.get("SMTP_URL", "")).scheme in ("smtp", "smtps") and env.get("EMAIL_FROM")):
        raise RuntimeError("EMAIL_SEND=smtp needs SMTP_URL and EMAIL_FROM")


def smtp(action: dict, env=os.environ) -> None:
    """Raises if any recipient did not get it."""
    url = urlsplit(env["SMTP_URL"])
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = env["EMAIL_FROM"], ", ".join(action["recipients"]), action["subject"]
    message["Date"], message["Message-ID"] = formatdate(), f"<{action['id']}@need2know>"
    if not is_person(Caller(action["person"], action["agent"])):
        message["X-AI-Generated"] = "true"  # the first line says it to people, this to programs
    message.set_content(action["body"])
    secure = ssl.create_default_context()
    with (smtplib.SMTP_SSL(url.hostname or "", url.port or 465, timeout=10, context=secure) if url.scheme == "smtps"
          else smtplib.SMTP(url.hostname or "", url.port or 587, timeout=10)) as server:
        if url.scheme == "smtp" and parse_qs(url.query).get("starttls") != ["0"]:
            server.starttls(context=secure)
        if url.username:
            server.login(unquote(url.username), unquote(url.password or ""))
        if missed := server.send_message(message):
            raise smtplib.SMTPRecipientsRefused(missed)


def fingerprint(to: list[str], subject: str, body: str) -> str:
    return hashlib.sha256(json.dumps([to, subject, body]).encode()).hexdigest()


def router(core) -> APIRouter:
    """`core` is the gateway module, as in ui.py."""
    api = APIRouter()
    store = core.store
    Who = Annotated[Caller, Depends(core.caller)]

    def person(who: Who) -> Caller:
        if not is_person(who):
            raise HTTPException(403, "only for the person, signed in on the web page", {"request-id": core.refuse("not_a_person", who.person, who.agent)})
        return who

    Person = Annotated[Caller, Depends(person)]

    def log(a: dict, step: str) -> None:
        store.record(str(uuid.uuid4()), a["person"], a["agent"], [], "none",
                     action=f"email:{step}:{a['id']}:{fingerprint(a['recipients'], a['subject'], a['body'])}")

    def recipients(to: list[str]) -> dict[str, dict]:
        return {r["address"]: r for r in store.rows("SELECT * FROM addresses WHERE address = ANY(%s)", (to,))}

    def may_receive(a: dict, known: dict[str, dict]) -> bool:
        """Can every recipient read all that the agent had read? An address nobody vouched for can read nothing."""
        core.permissions.containers(a["person"])  # no permission service, no mail, also when there is nothing to compare
        needed = set(a["containers"])
        if not needed:
            return True
        # everyone is looked up, also an address without a person, or the time taken would tell which one it was
        names = [known.get(address, {}).get("person") for address in a["recipients"]]
        rights = [set(core.permissions.containers(name or NOBODY)) for name in names]
        return all(name and needed <= may for name, may in zip(names, rights))

    def status(action_id: str, now: str, was: str) -> dict | None:
        """Moves on only from `was`, so of two clicks one wins."""
        found = store.rows("UPDATE actions SET status = %s WHERE id = %s AND status = %s RETURNING *", (now, action_id, was))
        return found[0] if found else None

    def send(a: dict, approved_as: str) -> str:
        """`a` is already claimed as "sending", so nobody else sends it."""
        try:
            log(a, approved_as)
            fine = may_receive(a, recipients(a["recipients"]))  # rights may have changed since the proposal
            log(a, "sending" if fine else "blocked")
        except Exception:  # nothing has left yet: back to waiting, for another try
            status(a["id"], "pending", "sending")
            raise
        if not fine:
            result = "blocked"
        elif os.environ.get("EMAIL_SEND") != "smtp":
            store.run("UPDATE actions SET in_inbox = true WHERE id = %s", (a["id"],))
            result = "sent"
        else:
            try:
                smtp(a)
                result = "sent"
            except (OSError, smtplib.SMTPException):  # some may have got it, so it is never tried again
                logging.getLogger(__name__).exception("mail %s not sent", a["id"])
                result = "failed"
        status(a["id"], result, "sending")
        if fine:
            log(a, result)
        return result

    def not_found(who: Caller, action_id: str) -> JSONResponse:
        return JSONResponse({"request_id": core.refuse(f"not_found:{action_id[:150]}", who.person, who.agent), "error": "not_found"}, 404)

    def own(who: Caller, action_id: str) -> dict | None:
        found = store.rows("SELECT * FROM actions WHERE id = %s AND person = %s AND (agent = %s OR %s)",
                           (action_id.replace("\0", "\ufffd"), who.person, who.agent, is_person(who)))
        return found[0] if found else None

    @api.post("/v1/actions/email", status_code=201)
    def propose(body: Proposal, who: Who):
        """Propose an e-mail. The person approves it, unless every recipient is pre-approved."""
        text = body.body
        if not is_person(who):
            text = f"[Written by an AI agent ({plain_name(who.agent)}) for {plain_name(who.person)}, sent through need2know.]\n\n{text}"
        a: dict = {"id": str(uuid.uuid4()), "person": who.person, "agent": who.agent, "recipients": list(dict.fromkeys(body.to)),
             "subject": body.subject, "body": text,
             "containers": sorted({r["container_id"] for r in store.reads(who.person, who.agent)})}

        def refused(code: int, error: str) -> JSONResponse:
            request_id = core.refuse(error, who.person, who.agent, action=f"email:refused:{a['id']}")
            return JSONResponse({"request_id": request_id, "error": error}, code)

        known = recipients(a["recipients"])
        if not may_receive(a, known):
            return refused(403, "not_allowed")
        log(a, "proposed")
        with store.connect() as db:
            db.execute("SELECT pg_advisory_xact_lock(3)")  # or many at once would all see room for one more
            free = db.execute("SELECT address FROM addresses WHERE preapproved AND address = ANY(%s)", (a["recipients"],)).fetchall()
            at_once = len(free) == len(a["recipients"])  # read here: it may have changed during the wait
            used = db.execute("SELECT count(*) FILTER (WHERE status = 'pending') AS waiting, count(*) FILTER (WHERE at_once AND"
                              " created_at > now() - interval '1 hour') AS sent FROM actions WHERE person = %s", (who.person,)).fetchone()
            if room := used["sent"] < AT_ONCE if at_once else used["waiting"] < WAITING:
                db.execute("INSERT INTO actions (id, person, agent, recipients, subject, body, containers, at_once, status)"
                           " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                           (a["id"], a["person"], a["agent"], Jsonb(a["recipients"]), a["subject"], a["body"], Jsonb(a["containers"]), at_once,
                            "sending" if at_once else "pending"))
        if not room:
            return refused(429, "too_many_sent" if at_once else "too_many_waiting")
        return {"request_id": str(uuid.uuid4()), "action_id": a["id"], "status": send(a, "preapproved") if at_once else "pending"}

    @api.get("/v1/actions")
    def waiting(who: Person):
        """Your own proposed e-mails, newest first."""
        rows = store.rows("SELECT id AS action_id, agent, recipients AS to, subject, body, status, created_at FROM actions"
                          " WHERE person = %s ORDER BY status = 'pending' DESC, created_at DESC LIMIT 100", (who.person,))
        return {"request_id": str(uuid.uuid4()), "actions": sorted(rows, key=lambda r: r["created_at"], reverse=True)}

    @api.get("/v1/actions/{action_id}")
    def look(action_id: str, who: Who):
        """What became of a proposed e-mail."""
        a = own(who, action_id)
        return {"request_id": str(uuid.uuid4()), "action_id": a["id"], "status": a["status"]} if a else not_found(who, action_id)

    @api.post("/v1/actions/{action_id}/decision")
    def decide(action_id: str, body: Decision, who: Person):
        """Approve or reject. Only the person can, never an agent."""
        a = own(who, action_id)
        if not a:
            return not_found(who, action_id)
        claimed = status(a["id"], "sending" if body.approve else "rejected", "pending")
        if not claimed:
            return JSONResponse({"request_id": core.refuse("already_decided", who.person, who.agent), "error": "already_decided"}, 409)
        if body.approve:
            result = send(claimed, "approved")
        else:
            log(claimed, "rejected")
            result = "rejected"
        return {"request_id": str(uuid.uuid4()), "action_id": a["id"], "status": result}

    def keep(known: Known, by: Caller) -> None:
        store.record(str(uuid.uuid4()), by.person, by.agent, [], "none",
                     action=f"address:{known.address}:{known.person or '-'}:{'preapproved' if known.preapproved else 'asks'}")
        store.run("INSERT INTO addresses VALUES (%s, %s, %s) ON CONFLICT (address) DO UPDATE SET person = excluded.person,"
                  " preapproved = excluded.preapproved", (known.address, known.person, known.preapproved))

    def forget(address: str, by: Caller) -> None:
        store.record(str(uuid.uuid4()), by.person, by.agent, [], "none", action=f"address:{address}:removed")
        store.run("DELETE FROM addresses WHERE address = %s", (address,))

    api.keep, api.forget = keep, forget  # type: ignore[attr-defined]
    operator = Caller("operator", "admin-token")

    @api.post("/admin/addresses", status_code=201, dependencies=[Depends(core.admin)])
    def add_address(body: Known):
        """Whose rights an address has, and whether mail to it needs no click."""
        keep(body, operator)

    @api.post("/admin/addresses/remove", dependencies=[Depends(core.admin)])
    def remove_address(body: Gone):
        """Forget an address. It then counts as an outsider."""
        forget(body.address, operator)
        return {"ok": True}

    @api.get("/admin/inbox", dependencies=[Depends(core.admin)])
    def inbox():
        """The local test inbox: what would have been sent."""
        return {"messages": store.rows("SELECT id AS action_id, recipients AS to, subject, body FROM actions WHERE in_inbox"
                                       " ORDER BY created_at DESC LIMIT 1000")}

    return api
