"""The gateway (docs/API.md). Order for every question: who, what may they see, search inside that, record."""
import hashlib
import hmac
import json
import logging
import os
import re
import sys
import uuid
from contextlib import asynccontextmanager
from itertools import zip_longest
from pathlib import Path
from typing import Annotated

import jwt
import psycopg
from fastapi import Depends, FastAPI, Header
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import AfterValidator, AwareDatetime, Field
from starlette.exceptions import HTTPException  # also what is raised for an unknown address

from need2know import embed, fetch, mail, metrics, models, money, redwood, settings, ui, web
from need2know.auth import Caller, is_person, verify, verify_login
from need2know.authz import Permissions, Unavailable
from need2know.store import Store
from need2know.trace import Stopped, Trace

TOKEN_SECRET, ADMIN_TOKEN = os.environ.get("TOKEN_SECRET", ""), os.environ.get("ADMIN_TOKEN", "")
store = Store(os.environ.get("DATABASE_URL", ""), os.environ.get("AUDIT_ANCHOR", ""))
permissions = Permissions(os.environ.get("OPENFGA_URL", ""), store.alone)
OIDC_ISSUER = os.environ.get("OIDC_ISSUER", "")
jwks = jwt.PyJWKClient(os.environ.get("OIDC_JWKS_URL", ""), timeout=5) if OIDC_ISSUER else None
# The same words whether nothing exists or it exists but is not yours, so a refusal reveals nothing.
NO_ACCESS = "This is not available with your access."
REPEATED = f"{NO_ACCESS} If you need it for your work, ask your team lead or an admin for access."
WEB_EMPTY = "I could not find that in your documents, and web search returned no pages just now. Try again in a few minutes."
NOT_IN_DOCS = "I could not find that in your documents. Turn on internet search to look outside the company."
KEPT_IN = ("This needs a word from your documents or an earlier answer, such as a place or a name. Those never go to the internet on "
           "their own. Choose one of these questions only if the word in it may be sent.")
ASK_BACK = "I am not sure what to search the internet for. Did you mean one of these? You can change the words before they are sent."
ASK_NAME = "This search would send a name to the internet. Nothing has been sent yet."
NOT_SENT = "I could not find that in your documents. Questions about the company itself are not sent to web search."
NOT_COVERED = "Not covered by what I could read."
NO_PART = "Not available with your access."  # like NO_ACCESS: the same words whatever exists
NOT_FOUND = "I could not find that in your documents or in the web results."
EMPTY = {NO_ACCESS, WEB_EMPTY, NOT_IN_DOCS, NOT_SENT, NOT_FOUND}
# below this a document has nothing to do with the question; the weakest real match among the samples scores -8.9
RELEVANT = -9.5
# The search is quick but rough, so rank these again. That costs most of the search time: on 120 benchmark questions the right
# text was in the first 8 for 115 with 20 and for 112 with 30.
CANDIDATES = 20
Name = Annotated[str, Field(min_length=1, max_length=150)]
# thousands of spaces in a row keep the patterns that read a question busy for seconds, and they say nothing
Text = Annotated[str, AfterValidator(lambda text: re.sub(r"\s+", lambda m: "\n" if "\n" in m[0] else " ", text))]


def warm_up() -> None:
    """Load the local model now, so the first person does not wait a minute for it."""
    try:
        models.ask(models.route("restricted"), "Say ok.", [])
    except models.Unavailable:
        pass  # the first question loads it


@asynccontextmanager
async def lifespan(_: FastAPI):
    if len(TOKEN_SECRET) < 32 or len(ADMIN_TOKEN) < 16:
        raise RuntimeError("TOKEN_SECRET (32+ chars) and ADMIN_TOKEN (16+ chars) are required")
    mail.check_settings()
    store.setup()
    settings.use(settings.Settings.model_validate(store.setting("defaults") or {}))
    embed.model()
    embed.ranker()
    metrics.watch()
    fetch.pool.submit(warm_up)
    try:
        permissions.setup()
    except Unavailable:
        pass  # start anyway and answer 503 until it is back
    yield
    store.pool.close()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


class Small:
    """Nobody has shown a token yet when a body is read, so a big one must not even get in. The biggest question with its
    history is well under this; the page that takes files has its own limit."""

    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            head = {k: v for k, v in scope["headers"]}
            size = head.get(b"content-length", b"0")
            most = ui.MAX_FILE + 1 if scope["path"].endswith("/documents") else 1_000_000
            if b"transfer-encoding" in head or not size.isdigit() or int(size) > most:
                answer = JSONResponse({"request_id": str(uuid.uuid4()), "error": "too_large", "detail": "too much text, or its length was not given"}, 413)
                return await answer(scope, receive, send)
        await self.inner(scope, receive, send)


app.add_middleware(Small)


def bearer(authorization: Annotated[str, Header()] = "") -> str:
    scheme, _, token = authorization.partition(" ")
    return token if scheme == "Bearer" else ""


def refuse(reason: str, person: str = "", agent: str = "", action: str = "") -> str:
    """Refusals are audited too, so that probing shows. Returns the request_id."""
    request_id = str(uuid.uuid4())
    store.record(request_id, person, agent, [], "none", refused=reason, action=action)
    return request_id


def identify(token: Annotated[str, Depends(bearer)]) -> tuple[Caller, frozenset[str]]:
    try:
        if jwks and jwt.get_unverified_header(token).get("alg") == "RS256":
            return verify_login(token, jwks.get_signing_key_from_jwt(token).key, OIDC_ISSUER)
        return verify(token, TOKEN_SECRET), frozenset()
    except jwt.PyJWKClientConnectionError:
        raise Unavailable("identity provider") from None  # 503: we cannot tell who this is
    except (jwt.InvalidTokenError, jwt.PyJWKClientError):
        # nothing in a bad token is trusted, so no name is recorded
        raise HTTPException(401, "invalid token", {"request-id": refuse("invalid_token")}) from None


def caller(who: Annotated[tuple[Caller, frozenset[str]], Depends(identify)]) -> Caller:
    return who[0]


def admin(token: Annotated[str, Depends(bearer)]) -> None:
    if not hmac.compare_digest(token.encode(), ADMIN_TOKEN.encode()):
        raise HTTPException(401, "admin token required", {"request-id": refuse("invalid_admin_token")})


def log_admin(action: str) -> None:
    """Whoever holds ADMIN_TOKEN has no name, but what was done with it is in the audit log, before it is done."""
    store.record(str(uuid.uuid4()), "operator", "admin-token", [], "none", action=f"admin:{action}")


class Chunk(settings.Input):
    chunk_id: Name
    doc_id: Name
    container_id: Name
    label: Name = "restricted"
    source_type: Name
    created_at: AwareDatetime
    text: str = Field(min_length=1, max_length=20_000)


class Grant(settings.Input):
    person: Name
    container_id: Name
    expires_at: AwareDatetime | None = None


class Revoke(settings.Input):
    person: Name
    container_id: Name


class Query(settings.Input):
    query: Text = Field(min_length=1, max_length=4_000)
    limit: int = Field(10, ge=1, le=100)


class Earlier(settings.Input):
    question: Text = Field(min_length=1, max_length=4_000)
    web: bool = False
    answer: Text = Field("", max_length=8_000)  # only ever shown to the local model


class Question(settings.Input):
    question: Text = Field(min_length=1, max_length=4_000)
    limit: int = Field(8, ge=1, le=20)
    web: bool = False  # off unless asked: the question itself leaves the company
    history: list[Earlier] = Field([], max_length=5)  # earlier questions, so a follow-up makes sense
    names_ok: list[Annotated[str, Field(max_length=200)]] = Field([], max_length=50)  # names the person agreed to send to web search


WORDS = {401: "unauthorized", 403: "not_allowed", 404: "not_found", 409: "conflict", 413: "too_large"}


@app.exception_handler(HTTPException)
def refused(_, exc: HTTPException) -> JSONResponse:
    """The number of the audit row if there is one, so that a refusal can be found there."""
    headers = dict(exc.headers or {})
    request_id = headers.pop("request-id", "") or str(uuid.uuid4())
    return JSONResponse({"request_id": request_id, "error": WORDS.get(exc.status_code, "invalid"), "detail": exc.detail}, exc.status_code, headers)


@app.exception_handler(RequestValidationError)
def not_valid(_, exc: RequestValidationError) -> Response:
    """Without what was sent: Infinity in it cannot be written as JSON, and that would be a 500."""
    told = [{k: e[k] for k in ("type", "loc", "msg")} for e in exc.errors()]
    return Response(json.dumps({"request_id": str(uuid.uuid4()), "error": "invalid", "detail": told}), 422, media_type="application/json")


@app.exception_handler(psycopg.Error)  # also when no connection is to be had
@app.exception_handler(Unavailable)
@app.exception_handler(models.Unavailable)
def unavailable(_, __) -> JSONResponse:
    return JSONResponse({"request_id": str(uuid.uuid4()), "error": "unavailable"}, 503)


@app.get("/health")
def health():
    """Is the gateway up?"""
    return {"ok": True}


STATIC = Path(__file__).parent / "static"


class Fresh(StaticFiles):
    """Browsers must ask whether a file changed, or people keep seeing the old page after an update."""

    def file_response(self, *args, **kw):
        response = super().file_response(*args, **kw)
        response.headers["Cache-Control"] = "no-cache"
        return response


app.mount("/ui/static", Fresh(directory=STATIC), name="static")


@app.get("/")
def page() -> FileResponse:
    # scripts only from here; the one other place the page may talk to is the identity provider
    idp = "/".join(OIDC_ISSUER.split("/")[:3])
    csp = f"default-src 'self'; connect-src 'self' {idp}; frame-ancestors 'none'; base-uri 'none'"
    return FileResponse(STATIC / "index.html", headers={"Content-Security-Policy": csp, "Cache-Control": "no-cache"})


@app.get("/ui/config")
def ui_config():
    return {"issuer": OIDC_ISSUER, "web": bool(os.environ.get("SEARXNG_URL")),
            "external": os.environ.get("EXTERNAL_MODEL", "")}


@app.post("/admin/chunks", status_code=201, dependencies=[Depends(admin)])
def add_chunk(chunk: Chunk):
    """Load one piece of text into a container."""
    log_admin(f"chunk:{chunk.chunk_id}:{chunk.container_id}:{chunk.label}")
    store.add({**chunk.model_dump(), "embedding": embed.passage(chunk.text)})


@app.post("/admin/grants", status_code=201, dependencies=[Depends(admin)])
def add_grant(grant: Grant):
    """Let a person read a container, optionally until a time."""
    log_admin(f"grant:{grant.person}:{grant.container_id}:{grant.expires_at or 'no end'}")
    permissions.grant(grant.person, grant.container_id, grant.expires_at)


@app.post("/admin/grants/revoke", dependencies=[Depends(admin)])
def revoke_grant(grant: Revoke):
    """Take that access away."""
    log_admin(f"revoke:{grant.person}:{grant.container_id}")
    permissions.revoke(grant.person, grant.container_id)
    return {"ok": True}


@app.get("/admin/audit/verify", dependencies=[Depends(admin)])
def audit_verify():
    """Is the audit log unchanged?"""
    return {"ok": store.audit_intact()}


@app.get("/v1/whoami")
def whoami(who: Annotated[Caller, Depends(caller)]):
    """Whose token this is. Not in the audit log: nothing is read."""
    return {"request_id": str(uuid.uuid4()), "person": who.person, "agent": who.agent, "is_person": is_person(who)}


@app.post("/v1/search")
def search(body: Query, who: Annotated[Caller, Depends(caller)]):
    """Ranked text the person may read. No model is used."""
    allowed = permissions.containers(who.person)
    chunks = store.search(body.query, embed.query(body.query), allowed, body.limit)
    store.note_reads(who.person, who.agent, chunks)
    request_id = str(uuid.uuid4())
    store.record(request_id, who.person, who.agent, chunks, embed.MODEL)  # no record, no answer
    return {"request_id": request_id, "chunks": chunks}


def reply(model: models.Model, question: str, texts: list[str], nothing: str, lookup=None, ask_public=None,
          ask_docs=None) -> str:
    """Each part of a message is answered on its own, company documents first.

    `lookup` (web search) is used only for a part the documents do not answer, or one about the outside world.
    `ask_public` answers from web pages alone: no company text is in that call, so another model may do it.
    """
    def ask(part: str, sources: list[str], public: bool = False) -> str:
        special = ask_public if public else ask_docs
        if part in before and not public and not web.stands_alone(part):  # "what is the exact amount": of what?
            part = f"{part} (asked right after: {before[part]})"
        text = special(part, sources) if special else models.ask(model, part, sources)
        return "" if "NO_ANSWER" in text or models.no_answer(text, part, sources) else models.plain(text.strip())

    asked = web.parts(question)
    before = {part: web.before(asked, i) for i, part in enumerate(asked) if i}
    answers = []
    for i, part in enumerate(asked):
        text = ask(part, texts) if texts and not (lookup and web.not_in_documents(part, texts)) else ""
        partly = text if lookup and web.MISSING.search(text) else ""
        if (not text or partly) and lookup and web.may_go_out(part):
            text = ""
            pages = lookup(web.query_for(asked, i))
            # unrelated documents beside the pages put a small model off, so mix them only if the part is about us
            for use_docs in (True, False) if texts and (web.COMPANY.search(part) or web.COMPARE.search(part)) else (False,):
                if not text and pages:
                    text = ask(part, texts + pages if use_docs else pages, public=not use_docs)
            if text:  # never let something from the web read like a company fact
                text = f"With web results: {text}"
            elif texts:  # a comparison the web cannot settle: at least give the company's side
                text = partly or ask(part, texts)
        answers.append(text)
    if not any(answers):
        return nothing
    if len(asked) == 1:
        return answers[0]
    return "\n\n".join(f"{i}. {part}\n{text or (NO_PART if nothing == NO_ACCESS else NOT_COVERED)}"
                       for i, (part, text) in enumerate(zip(asked, answers), 1))


def understand(body: Question) -> str:
    """The question with its spelling fixed and "it" or "that" filled in. Always the local model: it sees what
    was typed before, which may be confidential. If that fails, the question stays as typed."""
    if not body.history and web.clear(body.question):
        return body.question
    # an old answer helps with "the weather there"; otherwise its words only push the question the wrong way
    points = re.search(r"^\W*and\b|\b(there|it|its|they|them|their|that|those|these|this(?! (?:year|month|week|quarter|morning|evening)))\b", body.question, re.IGNORECASE)
    earlier = [(e.question, e.answer if points and i == len(body.history) else "") for i, e in enumerate(body.history, 1)]
    try:
        return web.understood(models.understand(models.route("restricted"), body.question, earlier), body.question,
                              [x for pair in earlier for x in pair])
    except models.Unavailable:
        return body.question


def titled(chunk: dict) -> str:
    """A piece from the middle of a document says little without the start of that document."""
    return f"[{' '.join(chunk['title'].split())}]\n{chunk['text']}" if chunk.get("title") else chunk["text"]


def look_up(question: str, allowed: list[str]) -> list[tuple[str, list[dict]]]:
    """What the search finds for each part of the question. Each has a search of its own: that finds as much as one search for
    all of them, and a text is then compared with one part instead of with every one."""
    asked = web.parts(question)
    if len(asked) < 2:
        return [(question, store.search(question, embed.query(question), allowed, CANDIDATES))]
    # "who approves that" finds nothing without the part before it; a long part has enough words of its own, even with a "their"
    alone = [f"{web.before(asked, i)} {part}" if i and len(web.topic(part)) < 4 else part for i, part in enumerate(asked)]
    return [(part, store.search(part, embed.query(part), allowed, CANDIDATES * 3 // 4)) for part in alone]


def relevant(searches: list[tuple[str, list[dict]]], limit: int, web_too: bool = True) -> list[dict]:
    """The texts that fit best, in that order, without those that have nothing to do with the question. They only
    distract the model, and their labels would decide which model may answer although they are not needed.
    Without web search the best one always stays: the model may see what the score does not."""
    each = [sorted(zip(embed.scores(part, [titled(c) for c in chunks]), chunks), key=lambda x: -x[0]) for part, chunks in searches]
    best, first = max((found[0] for found in each if found), key=lambda x: x[0], default=(0, {}))
    # next to a clear match, a weak one is noise; without one, a weak match may still be the answer
    floor = -6 if best > -5 else RELEVANT
    kept: dict[str, dict] = {}
    for turn in zip_longest(*each):  # the parts take turns, so the texts of one do not push out those of another
        for score, chunk in filter(None, turn):
            if score > floor or (chunk is first and not web_too):
                kept.setdefault(chunk["chunk_id"], chunk)
    return list(kept.values())[:limit]


def recent(t: Trace) -> list[dict]:
    try:
        return store.recent(t.data["person"], t.data["agent"])
    except psycopg.Error:
        return []


def explain(t: Trace, asked: set[str]) -> str:
    """What happened with the last questions, read from the record. No model: a small one invents reasons."""
    told: list[str] = []
    before = [p for p in recent(t) if p["question"] in asked]
    ids = [c["id"] for p in before for s in p["steps"] if s["step"] == "search" for c in s.get("chunks", [])]
    # a name is a part of what is locked, so only those they may read now
    still = store.readable(ids, permissions.containers(t.data["person"])) if ids else set()
    for past in before:
        steps = {s["step"]: s for s in past["steps"]}
        if "search" not in steps or len(told) == 3:  # a question about the chat is not one of them
            continue
        meant = steps.get("understand", {}).get("question") or past["question"]
        names = list(dict.fromkeys(c["id"].split("/")[-1].split("#")[0] for c in steps["search"].get("chunks", []) if c["id"] in still))
        lines = [f"You asked: \"{past['question']}\""]
        if meant.lower().strip(" ?") != past["question"].lower().strip(" ?"):
            lines.append(f"I took it as: \"{meant}\"")
        lines.append(f"Documents I used: {', '.join(names[:4])}" if names else "None of the documents you may read fitted.")
        if steps.get("web", {}).get("query"):
            lines.append(f"I searched the web for: {steps['web']['query']}")
        lines += [f"Left open: {part}" for part in past.get("open", [])]
        lines += [f"Not searched on the web, because it needs a word that may be confidential: {part}" for part in past.get("kept", [])]
        told.append("\n".join(lines))
    if not told:
        return "I have no record of an earlier question from the last half hour."
    return ("This is what I did with your last questions, newest first.\n\n" + "\n\n".join(told)
            + "\n\nIf I took a word the wrong way, correct it and ask again. One question at a time works best.")


def about_this_chat(who: Caller, t: Trace, asked: str, earlier: set[str]) -> dict:
    with t.step("explain"):
        request_id, text = str(uuid.uuid4()), explain(t, earlier)
    with t.step("audit"):
        store.record(request_id, who.person, who.agent, [], "about-this-chat")
    t.data.update(request_id=request_id, outcome="answered")
    return {"request_id": request_id, "answer": text, "label": "public", "model": "none", "sources": [], "understood": asked}


NEED_RATE = "I could not find today's exchange rate without the internet. Turn on internet search and ask again. Only the rate is looked up, the amount is not sent."
NO_RATE = "I could not get today's exchange rate just now. Try again in a few minutes."


def converted(who: Caller, t: Trace, asked: str, found: list[money.Amount], target: str, online: bool) -> dict:
    """"Convert it to USD": the amount comes from this message or the last answer, the sum is done here, no model."""
    request_id, sources = str(uuid.uuid4()), []
    if online:
        store.record(request_id, who.person, who.agent, [], "web-search")  # no record, nothing goes out
        with t.step("web") as s:
            s.update(query=f"exchange rates of the day, {target}", pages=[money.RATES])
            try:
                text = f"With web results: {money.convert(found, target)}"
                sources = [{"url": money.RATES, "title": "European Central Bank, euro reference rates"}]
            except models.Unavailable:
                text = NO_RATE
    else:
        text = NEED_RATE
    with t.step("audit"):
        store.record(request_id, who.person, who.agent, [{"chunk_id": f"web:{x['url']}", "label": "public"} for x in sources], "currency-conversion")
    t.data.update(request_id=request_id, outcome="answered" if sources else "not found")
    return {"request_id": request_id, "answer": text, "label": "public", "model": "none", "sources": [], "understood": asked,
            **({"web_sources": sources, "web_models": []} if online else {})}


CLEARER = 2  # a locked document counts as asked for if it fits this much better than anything they may read


def note_attempt(question: str, allowed: list[str], only: frozenset[str] | None, t: Trace) -> list[dict]:
    """Was this about a document the person may not read? For admins to check. This looks at locked documents, so its
    result must never reach the person, not even on the demo page: it runs beside the answer."""
    try:
        everywhere = [r["container_id"] for r in store.rows("SELECT DISTINCT container_id FROM chunks")]
        locked = [c for c in everywhere if c not in set(allowed) and (only is None or c in only)]
        found: dict[str, dict] = {}
        for part in web.parts(question) if locked else []:
            vector = embed.query(part)
            theirs = store.search(part, vector, allowed, 5) if allowed else []
            best = max(embed.scores(part, [titled(c) for c in theirs]), default=-99.0)
            hidden = store.search(part, vector, locked, 8)
            for score, c in zip(embed.scores(part, [titled(c) for c in hidden]), hidden):
                if score > max(RELEVANT, best + CLEARER):
                    found.setdefault(c["doc_id"], {"doc_id": c["doc_id"], "container": c["container_id"]})
        if found:
            store.note_attempt(t.data["person"], t.data["agent"], t.data["question"], list(found.values()))
        return list(found.values())
    except Exception:  # a missed note must not lose an answer
        logging.getLogger(__name__).exception("access attempt not checked")
        return []


def suggestions(body: Question, topics: list[str] | None = None) -> list[str]:
    message, earlier, outside = body.question, [e.question for e in body.history], body.web
    if earlier and web.only_points(message):
        message, earlier, outside = earlier[-1], earlier[:-1], True
    try:
        # one click sends a suggestion to web search, so then no text of a document may be in it
        return models.suggest(models.route("restricted"), message, earlier, outside, None if outside else topics)
    except models.Unavailable:
        return []


def name_it(questions: list[str], text: str) -> list[str]:
    try:
        return models.named(models.route("restricted"), questions, text)
    except models.Unavailable:
        return []


@app.post("/v1/suggest")
def suggest(body: Question, who: Annotated[Caller, Depends(caller)]):
    """Clearer ways to ask a question, from the person's own earlier questions. No document is read."""
    request_id = str(uuid.uuid4())
    store.record(request_id, who.person, who.agent, [], models.route("restricted").name, action="suggest")
    return {"request_id": request_id, "suggestions": suggestions(body)}


@app.post("/v1/answer")
def answer(body: Question, who: Annotated[Caller, Depends(caller)], x_trace_id: Annotated[str, Header()] = "",
           identity: Annotated[tuple[Caller, frozenset[str]] | None, Depends(identify)] = None):
    """Answer a question from the documents this person may read, plus the web if asked."""
    before: list[str] = []
    if not is_person(who):
        # what an agent types may come from a text it read, or from instructions hidden in one
        before = [r["label"] for r in store.reads(who.person, who.agent)]
        if body.web and before:
            return JSONResponse({"request_id": refuse("web_after_reading", who.person, who.agent), "error": "not_allowed"}, 403)
        body = body.model_copy(update={"names_ok": []})
    full = bool(identity and pages.roles_or_none(identity) & {"admin", "privileged"})  # type: ignore[attr-defined]
    return run(body, who, Trace(who.person, who.agent, body.question, x_trace_id), full_access=full, before=before)


def run(body: Question, who: Caller, t: Trace, only: frozenset[str] | None = None, full_access: bool = False,
        before: list[str] | None = None) -> dict:
    """The one answer path. `only` can narrow what is searched, never widen it. `before`: labels of what this agent read earlier;
    its question may repeat that, so they count when the model is chosen."""
    # "no access" would be wrong for someone who reads everything, or after searching the web
    nothing = NOT_FOUND if body.web else NOT_IN_DOCS if full_access else NO_ACCESS
    earlier = {e.question for e in body.history}
    typed, chat = web.about_chat(body.question) if body.history else (body.question, "")
    if typed and chat:
        body = body.model_copy(update={"question": typed})
    if body.web and body.history and body.history[-1].web and web.only_points(body.question):
        # "check online": the question before was already allowed on the web, so that one is meant
        body = body.model_copy(update={"question": body.history[-1].question, "history": body.history[:-1]})
    question = body.question
    try:
        if not typed:
            return about_this_chat(who, t, chat, earlier)
        told = (body.history[-1].question, body.history[-1].answer) if body.history else ("", "")
        sums: dict = {}
        if change := money.wanted(body.question, *told):
            sums = converted(who, t, body.question, *change, body.web)
            others = [p for p in web.parts(body.question) if not money.wanted(p, *told)]
            alone = len(others) == len(web.parts(body.question))  # no part is a conversion by itself, only all of them together
            others = [p for p in others if web.ASKS.match(p) or web.TELL.match(p) or not money.amounts(p)]  # "I have 500 dollars" is no question
            if alone or not others:
                return sums
            body = body.model_copy(update={"question": "? ".join(others)})  # the other questions are answered as usual
            question = body.question
        with t.step("identity") as s:
            s.update(person=who.person, via=who.agent)
        with t.step("permissions") as s:
            allowed = permissions.containers(who.person)
            if only is not None:
                allowed = [c for c in allowed if c in only]
            s.update(containers=len(allowed), names=sorted(allowed)[:20])
        if allowed or body.web:
            with t.step("understand") as s:
                s["question"] = question = understand(body)
        # the meaning of company words may be confidential: for the search and the local model, never shown or sent
        inside = settings.expand(question)
        # a word that only an earlier answer had may be confidential, so such a question stays with the local model
        from_answers = any(e.answer for e in body.history) and not web.known(question, " ".join([body.question, *(e.question for e in body.history)]))
        with t.step("search") as s:
            searches = look_up(inside, allowed)
            found_chunks = list({c["chunk_id"]: c for _, chunks in searches for c in chunks}.values())
            chunks = relevant(searches, body.limit, body.web)
            store.note_reads(who.person, who.agent, chunks)
            label = models.strictest([c["label"] for c in chunks])
            s.update(chunks=[{"id": c["chunk_id"], "label": c["label"]} for c in chunks],
                     left_out=len(found_chunks) - len(chunks))
        request_id = str(uuid.uuid4())
        found: dict[str, dict] = {}
        looked: list[str] = []
        web_models: set[str] = set()
        unclear: list[str] = []
        held: dict[str, list[str]] = {"names": [], "searches": []}  # waits for the person's yes

        def asks_first(queries: list[str], places: bool = False) -> bool:
            if names := web.names(queries, body.question, body.names_ok, places):
                held["names"] += [n for n in names if n not in held["names"]]
                held["searches"] += [q for q in queries if q not in held["searches"]]
            return bool(names)

        # what may leave: this message, and earlier ones that were already sent to web search
        sent = [w for e in body.history if e.web and (w := web.outside_words(e.question))]

        went = ""  # the wording of the part that was looked up last

        def lookup(part: str) -> list[str]:
            nonlocal went
            own = web.typed_for(part, question, body.question)  # nothing of the other questions in this message goes out
            out = web.leaving(part, own, sent)
            if out is None:
                return []
            went = out
            if out != part and web.POINTS.search(out):  # what "there" stands for may not go out, and guessing it is wrong
                better = web.cleared(part, own, sent)
                if not better:
                    unclear.append(part)
                    return []
                went = out = better
            pages: list[dict] = []
            with t.step("plan") as s:
                try:  # the local model picks the words, and it is only shown text that may go out
                    planned = [] if web.WEATHER.search(out) else models.searches(models.route("restricted"), out, web.outside_words(own), sent)
                    if not planned and not web.WEATHER.search(out):
                        unclear.append(out)
                        return []
                except models.Unavailable:
                    planned = []
                queries = web.allowed(planned, own, sent)
                if planned and not queries and web.stands_alone(out):  # the typed words may go out even if the planned ones may not
                    queries = [web.tidy(out)]
                if planned and not queries:  # it only makes sense with words about the company, so the person decides
                    unclear.append(out)
                    return []
                queries = [web.at_home(q, body.question, " ".join(sent)) for q in queries or [out]]
                s["queries"] = queries
                forecast = bool(web.WEATHER.search(out))
                if asks_first(queries, places=forecast):
                    s["asked_first"] = True
                    return []
            with t.step("web") as s:
                if not found:
                    store.record(request_id, who.person, who.agent, [], "web-search")  # no record, nothing goes out
                pages = web.weather(out)
                if pages:
                    queries = [pages[0]["title"]]  # what went out: the place, not the question
                elif forecast and asks_first(queries):  # no forecast, so the whole question would go out
                    return []
                else:
                    pages = web.search_all(queries)
                s["query"], s["pages"] = " | ".join(queries), [w["url"] for w in pages]
            looked.extend(queries)
            found.update({w["url"]: w for w in pages})
            if not pages:
                return []
            with t.step("read") as s:
                texts = web.read(out, pages)
                s["passages"] = len(texts)
            return texts

        def ask_public(part: str, pages: list[str]) -> str:
            """Only the typed words and public pages, both already outside, so this is routed as public."""
            if said := web.forecast_for(part, pages):
                return said
            try:
                with t.step("public") as s:
                    outside = models.route("public")
                    s.update(label="public", model=outside.name, where=models.where(outside))
                    web_models.add(outside.name)
                    return models.ask(outside, went, pages)
            except models.Unavailable:
                return ask_docs(part, pages)

        read_docs = False

        def ask_docs(part: str, sources: list[str]) -> str:
            nonlocal read_docs
            read_docs = True
            with t.step("model") as s:
                s.update(model=model.name, where=models.where(model))
                return models.ask(model, settings.expand(part), sources)

        if body.web and body.history and web.only_points(body.question):
            # it points to an earlier question, which may be confidential: the person decides which words are sent
            unclear.append(body.question)
            name, text, chunks = "none", ASK_BACK, []
        elif chunks or body.web:  # the label is only known now, so the model is chosen now
            with t.step("route") as s:
                model = models.route(models.strictest([label, *(before or []), *(["restricted"] if from_answers or inside != question else [])]))
                s.update(label=label, model=model.name, where=models.where(model))
            name = model.name
            text = reply(model, question, [titled(c) for c in chunks], nothing, lookup if body.web else None,
                         ask_public, ask_docs)
            t.data["open"] = re.findall(rf"^\d+\. (.+)\n(?:{re.escape(NOT_COVERED)}|{re.escape(NO_PART)})", text, re.MULTILINE)
            if held["names"]:
                text = ASK_NAME if text == nothing else f"{text}\n\n{ASK_NAME}"
            elif text == nothing and not found:
                text = (KEPT_IN if from_answers or chunks else ASK_BACK) if unclear else WEB_EMPTY if looked else (NOT_SENT if full_access else NO_ACCESS) if body.web else text
            elif unclear and chunks:
                text += f"\n\n{KEPT_IN}"
        else:  # nothing they may read fits: no model call, and no hint that anything else exists
            name, text = "none", nothing
        if found_chunks and not {c["container_id"] for c in found_chunks} <= set(permissions.containers(who.person)):
            # a right ended while the model was writing
            text, label, chunks, found_chunks, unclear, read_docs = NO_ACCESS, "public", [], [], [], False
            held["names"].clear()
        t.data["kept"] = unclear
        refused = text == NO_ACCESS
        t.data["outcome"] = "refused" if refused else "asked back, because the search needed words that may be confidential" if text in (ASK_BACK, KEPT_IN) else "asked before sending a name" if held["names"] else "not found" if text in EMPTY else "answered"
        if refused and sum(x.get("outcome") == "refused" for x in recent(t)) >= 2:
            text = REPEATED  # counts refusals of any kind, so it says nothing about what exists
        if sums:
            text = f"{sums['answer']}\n\n{text}"
        if chat:
            text += f"\n\n{explain(t, earlier)}"
        # with no answer, the first words of what was found shape the suggestions, so those texts count as used
        hinted = found_chunks if text in EMPTY and text != NO_ACCESS else []
        store.note_reads(who.person, who.agent, hinted)
        with t.step("audit"):
            used = chunks + [c for c in hinted if c not in chunks] + [{"chunk_id": f"web:{url}", "label": "public"} for url in found]
            store.record(request_id, who.person, who.agent, used, " + ".join([name, *sorted(web_models - {name})]),
                         action=f"answer:{hashlib.sha256(json.dumps([typed, text]).encode()).hexdigest()}")  # proves later what was asked and said
        t.data.update(request_id=request_id, label=label, model=name)
        sources = [{"chunk_id": c["chunk_id"], "doc_id": c["doc_id"], "name": redwood.name_of(c["doc_id"], c.get("container_id", ""), c.get("title") or c["text"])}
                   for c in chunks if read_docs]
        out: dict = {"request_id": request_id, "answer": text, "label": label, "model": name, "sources": sources,
               "understood": question, "ai_generated": bool(read_docs or web_models)}
        if text in EMPTY and text != NO_ACCESS:
            out["suggestions"] = suggestions(body, list(dict.fromkeys(" ".join(titled(c).split())[:80] for c in found_chunks))[:8])
        if held["names"]:
            out["confirm"] = held
        if not full_access:
            # after the answer is made, and never part of it
            fetch.pool.submit(note_attempt, inside, allowed, only, t)
        if body.web:
            out["web_sources"] = sums.get("web_sources", []) + [{"url": w["url"], "title": w["title"]} for w in found.values()]
            out["web_models"] = sorted(web_models)
            if unclear:
                named = [text[:400]] if chunks else [" ".join(e.answer[:400] for e in body.history)] if from_answers else []
                out["suggestions"] = name_it(unclear, named[0]) if named and KEPT_IN in text else suggestions(body)
        return out
    except Stopped:
        t.data["outcome"] = "stopped"
        t.data["request_id"] = refuse("stopped", who.person, who.agent)
        raise HTTPException(409, "stopped", {"request-id": t.data["request_id"]}) from None
    finally:
        t.finish(store.save_trace)


@app.get("/v1/chunks/{chunk_id:path}")
def get_chunk(chunk_id: str, who: Annotated[Caller, Depends(caller)]):
    """One piece of text, if the person may read it."""
    chunk_id = chunk_id.replace("\0", "\ufffd")  # PostgreSQL cannot take a NUL, and no id has one
    chunk = store.get(chunk_id, permissions.containers(who.person))
    if chunk is None:  # hidden and missing are the same answer
        request_id = refuse(f"not_found:{chunk_id[:150]}", who.person, who.agent)
        return JSONResponse({"request_id": request_id, "error": "not_found"}, 404)
    store.note_reads(who.person, who.agent, [chunk])
    request_id = str(uuid.uuid4())
    store.record(request_id, who.person, who.agent, [chunk], embed.MODEL)
    return {"request_id": request_id, "chunk": chunk}


pages = ui.router(sys.modules[__name__])  # last, so it sees everything above
app.include_router(pages)
mails = mail.router(sys.modules[__name__])
app.include_router(mails)


@app.post("/admin/sync", dependencies=[Depends(admin)])
def sync_grants():
    """Give every user in the identity provider the access their roles allow."""
    log_admin("sync")
    return {"users": pages.sync_all()}  # type: ignore[attr-defined]
