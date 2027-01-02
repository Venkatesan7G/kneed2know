"""The gateway (docs/API.md). Order for every question: who, what may they see, search inside that, record."""
import contextvars
import hashlib
import hmac
import json
import logging
import os
import re
import sys
import threading
import uuid
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from itertools import zip_longest
from pathlib import Path
from typing import Annotated

import anyio.to_thread
import jwt
import psycopg
from fastapi import Depends, FastAPI, Header
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from psycopg_pool import PoolTimeout
from pydantic import AfterValidator, AwareDatetime, Field
from starlette.exceptions import HTTPException  # also what is raised for an unknown address

from need2know import embed, fetch, librarian, mail, metrics, models, money, redwood, settings, trace, ui, web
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
NO_ACCESS = "I found nothing about this in the documents you may read."  # the same words whether or not a locked one exists
REPEATED = f"{NO_ACCESS} For something general, turn on internet search. If you need more documents for your work, ask your team lead or an admin."
WEB_EMPTY = "I could not find that in your documents, and web search returned no pages just now. Try again in a few minutes."
NOT_IN_DOCS = "I could not find that in your documents. Turn on internet search to look outside the company."
KEPT_IN = ("This needs a word from your documents or an earlier answer, such as a place or a name. Those never go to the internet on "
           "their own. Choose one of these questions only if the word in it may be sent.")
ASK_BACK = "I am not sure what to search the internet for. Did you mean one of these? You can change the words before they are sent."
ASK_WORDS = "I found nothing about this in the documents you may read. I can search the internet, but your question is about your company. Nothing has been sent yet."
ASK_NAME = "This search would send a name to the internet. Nothing has been sent yet."
NOT_SENT = "I could not find that in your documents. Questions about the company itself are not sent to web search."
ONLY_US = "I found nothing about this in the documents you may read. Only your company can know this, so I did not search the internet."
NOT_COVERED = "Not covered by what I could read."
NO_PART = "Nothing about this in the documents you may read."  # like NO_ACCESS: the same words whatever exists
NOT_FOUND = "I could not find that in your documents or in the web results."
EMPTY = {NO_ACCESS, WEB_EMPTY, NOT_IN_DOCS, NOT_SENT, NOT_FOUND, ONLY_US}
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


def keep_rights(over: threading.Event, every: float = 300) -> None:
    """A role taken away in Keycloak itself counts here within minutes, not at the next start."""
    while not over.wait(every):
        try:
            pages.sync_people()  # type: ignore[attr-defined]
        except (Unavailable, psycopg.Error, PoolTimeout) as exc:  # the next round tries again, and whoever is down refuses questions anyway
            logging.getLogger(__name__).warning("rights were not brought up to date: %s", type(exc).__name__)


@asynccontextmanager
async def lifespan(_: FastAPI):
    if len(TOKEN_SECRET) < 32 or len(ADMIN_TOKEN) < 16:
        raise RuntimeError("TOKEN_SECRET (32+ chars) and ADMIN_TOKEN (16+ chars) are required")
    mail.check_settings()
    store.setup()
    settings.use(settings.Settings.model_validate(store.setting("defaults") or {}))
    # every running answer keeps one thread for seconds. With the usual 40, the pages would stand still for everybody once 40 people ask
    anyio.to_thread.current_default_thread_limiter().total_tokens = 200
    embed.model()
    embed.scores("is it ready", ["word " * n for n in range(5, 340, 12)])  # as many and as long as real ones, so nobody waits for the first time
    metrics.watch()
    fetch.afterwards.submit(warm_up)
    try:
        permissions.setup()
    except Unavailable:
        pass  # start anyway and answer 503 until it is back
    over = threading.Event()
    threading.Thread(target=keep_rights, args=(over,), daemon=True).start()
    yield
    over.set()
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


def refuse(reason: str, person: str = "", agent: str = "", action: str = "", read: Sequence[dict] = ()) -> str:
    """Refusals are audited too, so that probing shows, with the texts a model had been given by then. Returns the request_id."""
    request_id = str(uuid.uuid4())
    store.record(request_id, person, agent, list(read), "unknown" if read else "none", refused=reason, action=action)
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
    history: list[Earlier] = Field([], max_length=10)  # earlier questions, so a follow-up makes sense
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
          ask_docs=None, asked: list[str] | None = None, may=None) -> str:
    """Each part of a message is answered on its own, company documents first.

    `lookup` (web search) is used only for a part the documents do not answer, or one about the outside world.
    `ask_public` answers from web pages alone: no company text is in that call, so another model may do it.
    """
    def ask(part: str, sources: list[str], public: bool = False) -> str:
        special = ask_public if public else ask_docs
        if part in before and not public and not web.stands_alone(part):  # "what is the exact amount": of what?
            part = f"{part} (asked right after: {before[part]})"
        if not public and web.unheard(part, sources):
            return ""
        text = special(part, sources) if special else models.ask(model, part, sources)
        if isinstance(text, models.Found):
            return text
        return "" if "NO_ANSWER" in text or models.no_answer(text, part, sources) or (not public and models.lacking(text)) else models.plain(text.strip())

    asked = asked or web.parts(question)
    before = {part: web.before(asked, i) for i, part in enumerate(asked) if i}
    answers = []
    for i, part in enumerate(asked):
        text = ask(part, texts) if texts and not (lookup and web.not_in_documents(part, texts)) else ""
        ours = text if isinstance(text, models.Found) and text.partly else ""  # it stays, and the web adds what is missing
        partly = ours or (text if lookup and not isinstance(text, models.Found) and web.MISSING.search(text) else "")
        if lookup and (web.may_go_out(part) if partly else not text and (may or web.may_go_out)(part)):
            text = ""
            pages = lookup(web.query_for(asked, i))
            # unrelated documents beside the pages put a small model off, so mix them only if the part is about us
            for use_docs in (True, False) if texts and (web.COMPANY.search(part) or web.COMPARE.search(part)) else (False,):
                if not text and pages:
                    text = ask(part, texts + pages if use_docs else pages, public=not use_docs)
            if text:  # never let something from the web read like a company fact
                text = f"{ours}\n\nWith web results: {text}" if ours else f"With web results: {text}"
            elif texts:  # a comparison the web cannot settle: at least give the company's side
                text = partly or ask(part, texts)
        answers.append(text)
    if not any(answers):
        return nothing
    if len(asked) == 1:
        return answers[0]
    return "\n\n".join(f"{i}. {part}\n{text or (NO_PART if nothing == NO_ACCESS else NOT_COVERED)}"
                       for i, (part, text) in enumerate(zip(asked, answers), 1))


def understand(body: Question) -> tuple[str, list[librarian.Need]]:
    """The message with its spelling fixed and "it" or "that" filled in, and each thing it asks for. Always the local model: it sees
    what was typed before, which may be confidential. If that fails, the message counts as typed."""
    if not body.history and web.clear(body.question):
        return body.question, [librarian.Need(part) for part in web.parts(body.question)]
    earlier = [(e.question[:300], e.answer[:400]) for e in body.history]  # what the model is shown; comparing with more costs seconds
    try:
        out = models.understand(models.route("restricted"), body.question, earlier)
    except models.Unavailable:
        out = ""
    if out.strip(" .:\n").upper() == "CHAT":
        return body.question, []
    return librarian.read_needs(out, body.question, earlier)


def from_documents(body: Question, who: Caller, t: Trace, needs: list[librarian.Need], allowed: list[str], nothing: str,
                   before: list[str], read: dict[str, dict]) -> tuple[str, list[str], set[str], dict[str, models.Found]]:
    """(answer, documents it stands on, models used, answer to each need). Each need gets its own texts and, if those do not answer it, one second look
    with other words. `read` collects every text a model is given, so that the record has them even if this stops halfway."""
    behind = {p["question"]: p.get("docs", []) for p in reversed(recent(t))} if body.history else {}
    used: set[str] = set()
    typed = " ".join([body.question, *(e.question[:300] for e in body.history)])  # comparing with more costs seconds
    down = threading.Event()
    needs, rest = needs[:librarian.MOST], needs[librarian.MOST:]

    def fetch(need: librarian.Need, more: str = "", had: Sequence[dict] = ()) -> list[dict]:
        ask, again = settings.expand(need.ask), bool(more)
        # the last answers count even if nothing points to them: people stay on a subject without saying so
        meant = [body.history[i] for i in need.back] or body.history[-1:]
        talked, near = ([d for e in some for d in behind.get(e.question, [])][:3] for some in (meant, body.history[:-4:-1]))
        if not librarian.told(need.ask, body.question.lower()):
            more = f"{more} {body.question[:300]}".strip()  # "what about sick days" became a question on holidays
        if need is not needs[0] and librarian.POINTS.search(need.ask):
            more = f"{more} {needs[0].ask}".strip()  # "what can that customer use"
        with t.step("search") as s:
            if again:  # first, so that somebody who is waiting sees it
                s["again"] = more if ask == need.ask else "other words"  # the meaning of a company word is never shown
            ranked = [c for c in librarian.gather(ask, store, allowed, talked, more, near) if c["chunk_id"] not in {x["chunk_id"] for x in had}]
            chunks = librarian.pick(ranked, talked, body.limit if "limit" in body.model_fields_set else librarian.TEXTS)
            store.note_reads(who.person, who.agent, chunks)
            s.update(chunks=[{"id": c["chunk_id"], "label": c["label"]} for c in chunks], left_out=max(0, len(ranked) - len(chunks)))
        read.update({c["chunk_id"]: c for c in chunks})
        return chunks

    def answer(need: librarian.Need, chunks: list[dict]) -> tuple[models.Found, list[str]]:
        ask = settings.expand(need.ask)
        told = "".join(f"Earlier question: {e.question[:300]}\nEarlier answer: {' '.join(e.answer.split())[:600]}\n"
                       for e in (body.history[i] for i in need.back) if e.answer)
        only_this = "Answer only this" if len(needs) > 1 else "Answer this"
        # with its whole message if the question points to another one in it: "who owns KfW, and what do we want from them"
        points = len(needs) > 1 and need is not needs[0] and librarian.POINTS.search(need.ask)
        put = f"{told}The person now wrote: {body.question[:600]}\n{only_this}: {ask}" if told or points or need.ask not in body.question else ask
        # an earlier answer and the meaning of a company word may be confidential, and so may what is repeated from an answer
        private = bool(told) or ask != need.ask or (any(e.answer for e in body.history)
                                                    and (bool(web.DOUBTS.search(body.question)) or not web.known(need.ask, typed)))
        best: tuple[models.Found, list[str]] = (models.Found(), [])
        clear = any(c["score"] > librarian.CLEAR for c in chunks)
        if body.web and (web.ONLINE.search(body.question) or (web.LAW.search(need.ask) and not web.COMPANY.search(need.ask))
                         or (not clear and web.not_in_documents(need.ask, [librarian.titled(c) for c in chunks]))):
            return best  # the person wants the world outside
        for look in range(2):
            if not chunks:
                break
            with t.step("route") as s:
                # the strictest text for any part of the message decides for all: its questions belong together
                label = models.strictest([*(c["label"] for c in list(read.values())), *before, *(["restricted"] if private else [])])
                model = models.route(label)
                s.update(label=label, model=model.name, where=models.where(model))
            with t.step("model") as s:
                s.update(model=model.name, where=models.where(model))
                texts = [librarian.titled(c) for c in chunks]
                if down.is_set():
                    raise models.Unavailable("it just failed for another question")
                try:
                    try:
                        out = models.ask(model, put, texts)
                    except models.Unavailable:
                        if models.where(model) == "local":
                            raise
                        model = models.route("restricted")  # the one in the house may read everything
                        s.update(model=model.name, where=models.where(model))
                        out = models.ask(model, put, texts)
                except BaseException:
                    down.set()
                    raise
                used.add(model.name)
                # an answer on a name that is in none of its texts is about somebody else
                strangers = web.unheard(need.ask, [*texts, told])
                good = models.Found() if strangers else models.judged(model, ask, out, texts)
            if not good and not best[0] and not strangers and librarian.helps(out, ask, chunks):
                near = models.Found(models.plain(out.strip()))
                near.partly = True  # kept, but something better is still looked for
                best = near, librarian.behind(out[:4000], chunks)
            if good:
                best = good, librarian.behind(out[:4000], chunks)
                break
            more = "" if look else librarian.look_again(out, ask) or models.other_words(model, ask)
            # another model call only if this time something clearly fits
            chunks = [c for c in fetch(need, more, chunks) if c["score"] > librarian.CLEAR] if more else []
        return best

    fetched = [fetch(n) for n in needs]
    def beside(i: int, need: librarian.Need, texts: list[dict]) -> tuple[models.Found, list[str]]:
        with trace.part(f"part {i}"):
            return answer(need, texts)

    def answers(some: list[librarian.Need], texts: list[list[dict]]) -> list[tuple[models.Found, list[str]]]:
        if len(some) < 2:
            return [answer(n, c) for n, c in zip(some, texts)]
        # two at a time, as many as the model takes; each in a copy of this context, or its time would belong to no answer
        with ThreadPoolExecutor(2) as pool:
            jobs = [pool.submit(contextvars.copy_context().run, beside, i, n, c) for i, (n, c) in enumerate(zip(some, texts), 1)]
            try:
                return [job.result() for job in jobs]
            except BaseException:  # stopped, or the model is down: the waiting ones would only hit the same
                pool.shutdown(cancel_futures=True)
                raise

    alone = list(zip(needs, fetched))
    # a name that no text has must not sink the question it would be joined with
    if not any(web.unheard(n.ask, [librarian.titled(c) for c in cs]) for n, cs in alone):
        needs, fetched = librarian.together(needs, fetched, body.question)
    found = answers(needs, fetched)
    if body.web and len(needs) < len(alone):
        # what is still open goes to the web one question at a time, so that words about the company do not leave with another one
        joined = list(zip(needs, found))
        again = [(n, c) for need, (text, _) in joined if not text or text.partly for n, c in alone if n.ask in need.ask and n.ask != need.ask]
        needs = [n for need, _ in joined for n in ([x for x, _ in again if x.ask in need.ask] or [need])]
        new = {n.ask: got for (n, _), got in zip(again, answers([n for n, _ in again], [c for _, c in again]))}
        old = {n.ask: got for n, got in joined}
        found = [new.get(n.ask) or old[n.ask] for n in needs]
    docs = list(dict.fromkeys(d for _, ds in found for d in ds))
    each = {n.ask: text for n, (text, _) in zip(needs, found)}
    if not any(text for text, _ in found):
        return from_documents(body, who, t, rest, allowed, nothing, before, read) if rest else (nothing, docs, used, {})
    missing = NO_PART if nothing == NO_ACCESS else NOT_COVERED
    parts: list[str] = [f"{i}. {n.ask}\n{text or missing}" for i, (n, (text, _)) in enumerate(zip(needs, found), 1)] if len(needs) > 1 else [found[0][0]]
    if rest:
        parts.append(f"I answer {librarian.MOST} questions at a time. Ask again for: {' '.join(n.ask for n in rest)}")
    return "\n\n".join(parts), docs, used, each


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
    each = [sorted(zip(embed.scores(part, [librarian.titled(c) for c in chunks]), chunks), key=lambda x: -x[0]) for part, chunks in searches]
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
        names = list(dict.fromkeys(c["id"].split("/")[-1].split("#")[0] for s in past["steps"] if s["step"] == "search"
                                   for c in s.get("chunks", []) if c["id"] in still))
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


SMALL_TALK = ("I am here to help. I answer questions from the documents you may read and show you which ones I used. "
              "Just ask in your own words, for example about a rule, a customer or a date. If an answer missed the point, tell me what you were looking for.")


def small_talk(who: Caller, t: Trace, asked: str) -> dict:
    request_id = str(uuid.uuid4())
    with t.step("audit"):
        store.record(request_id, who.person, who.agent, [], "small-talk")
    t.data.update(request_id=request_id, outcome="answered")
    return {"request_id": request_id, "answer": SMALL_TALK, "label": "public", "model": "none", "sources": [], "understood": asked}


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
            best = max(embed.scores(part, [librarian.titled(c) for c in theirs]), default=-99.0)
            hidden = store.search(part, vector, locked, 8)
            for score, c in zip(embed.scores(part, [librarian.titled(c) for c in hidden]), hidden):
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
    if chat and (typed or web.DOUBTS.search(body.question)):  # "you said three, isn't it four?" asks about the documents again
        typed, chat = body.question, ""
    if body.web and body.history and body.history[-1].web and web.only_points(body.question):
        # "check online": the question before was already allowed on the web, so that one is meant
        body = body.model_copy(update={"question": body.history[-1].question, "history": body.history[:-1]})
    question = body.question
    read: dict[str, dict] = {}  # every text a model was given, for the record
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
        needs = [librarian.Need(question)]
        if allowed or body.web:
            with t.step("understand") as s:
                question, needs = understand(body)
                if body.web and needs:  # what is searched outside is built from these words, so they are checked against the typed ones
                    fair = web.understood(question, body.question, [x for e in body.history for x in (e.question[:300], e.answer[:400])])
                    if fair != question:
                        question, needs = fair, [librarian.Need(fair)]
                # one question each: a name that no text has must not sink the other half, nor may words about the company leave with it
                needs = [librarian.Need(part, n.back) for n in needs for part in web.parts(n.ask)]
                s.update(question=question, parts=len(needs))
            if not needs:  # hello, thanks, "what can you do": nothing to look up
                # unless a text clearly fits: "I cut my finger, do I have to tell anyone" is about the safety rules
                seen = librarian.gather(body.question, store, allowed, []) if allowed and len(body.question.split()) > 3 else []
                if not seen or seen[0]["score"] <= librarian.CLEAR:
                    return small_talk(who, t, body.question)
                needs = [librarian.Need(body.question)]
        inside = settings.expand(question)  # the meaning of company words may be confidential: never shown or sent
        # a word that only an earlier answer had may be confidential, so such a question stays with the local model
        from_answers = any(e.answer for e in body.history) and (
            bool(web.DOUBTS.search(body.question)) or not web.known(question, " ".join([body.question, *(e.question[:300] for e in body.history)])))
        # the documents first, the same way for both positions of the switch. For somebody without any rights too: nothing is found, and it looks the same
        text, docs, used_models, mine = from_documents(body, who, t, needs, allowed, nothing, before or [], read)
        chunks = list(read.values())
        label, found_chunks = models.strictest([c["label"] for c in chunks]), chunks
        request_id = str(uuid.uuid4())
        found: dict[str, dict] = {}
        looked: list[str] = []
        web_models: set[str] = set()
        unclear: list[str] = []
        inner: list[str] = []  # what only the company can know
        held: dict[str, list[str]] = {"names": [], "searches": []}  # waits for the person's yes

        def asks_first(queries: list[str], places: bool = False) -> bool:
            if names := web.names(queries, body.question, body.names_ok, places):
                held["names"] += [n for n in names if n not in held["names"]]
                held["searches"] += [q for q in queries if q not in held["searches"]]
            return bool(names)

        # what may leave: this message, and earlier ones that were already sent to web search. Not if the switch was on, but the documents answered
        stayed = {p["question"] for p in recent(t) if not any(x["step"] == "web" and x.get("query") for x in p.get("steps", []))} if body.web and body.history else set()
        sent = [w for e in body.history if e.web and e.question not in stayed and (w := web.outside_words(e.question[:300]))]

        def own_words_ok(part: str) -> bool:
            """May a search be planned? One about the company only for a person, who sees the exact words first."""
            return web.may_go_out(part) or ((is_person(who) or only is not None) and not web.DOUBTS.search(part))

        went = ""  # the wording of the part that was looked up last

        def lookup(part: str) -> list[str]:
            nonlocal went
            if not web.WEATHER.search(part) and not web.ONLINE.search(body.question) and models.only_inside(models.route("restricted"), part):
                inner.append(part)
                return []
            own = web.typed_for(part, question, body.question)  # nothing of the other questions in this message goes out
            ours = not web.may_go_out(part)
            out = own if ours else web.leaving(part, own, sent)
            if not out:
                return []
            went = out
            if not ours and out != part and web.POINTS.search(out):  # what "there" stands for may not go out, and guessing it is wrong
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
                queries = [web.tidy(q) for q in planned] if ours else web.allowed(planned, own, sent)
                if ours and (new := [q for q in queries if q not in body.names_ok]):  # sent only if the person has said yes to these very words
                    held["names"] += new
                    held["searches"] += new
                    s["asked_first"] = True
                    return []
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
                # the very words, so that it can be shown later what left the company. No record, nothing goes out
                store.record(request_id, who.person, who.agent, [], "web-search", action=f"web:{' | '.join(queries)}"[:400])
                pages = web.weather(out)
                if pages:
                    queries = [pages[0]["title"]]  # what went out: the place, not the question
                elif forecast and asks_first(queries):  # no forecast, so the whole question would go out
                    return []
                else:
                    try:
                        pages = web.search_all(queries)
                    except models.Unavailable:  # what the documents answered is still worth having
                        s["failed"] = True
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
                return models.Found(said)
            try:
                with t.step("public") as s:
                    outside = models.route("public")
                    # a name nobody agreed to send is left out for the external model as well
                    put = " / ".join(looked) if models.where(outside) == "external" and web.names([went], body.question, body.names_ok) else went
                    try:
                        out = models.ask(outside, put, pages)
                    except models.Unavailable:
                        if models.where(outside) == "local":
                            raise
                        outside = models.route("restricted")
                        out = models.ask(outside, went, pages)
                    s.update(label="public", model=outside.name, where=models.where(outside))
                    web_models.add(outside.name)
                # the local model checks it against the clearer wording, which may hold words that do not leave
                return models.judged(models.route("restricted"), part, out, pages)
            except models.Unavailable:
                return models.Found()

        read_docs = any(mine.values())

        def ask_docs(part: str, sources: list[str]) -> models.Found:
            """What the documents said. With web pages among the sources both are compared, which takes another call."""
            nonlocal read_docs
            if sources == texts:
                return mine.get(part, models.Found())
            read_docs = True
            with t.step("route") as s:
                model = models.route(models.strictest([label, *(before or []), *(["restricted"] if from_answers or inside != question else [])]))
                s.update(label=label, model=model.name, where=models.where(model))
            with t.step("model") as s:
                s.update(model=model.name, where=models.where(model))
                used_models.add(model.name)
                return models.judged(model, settings.expand(part), models.ask(model, settings.expand(part), sources), sources)

        if body.web and body.history and web.only_points(body.question):
            # it points to an earlier question, which may be confidential: the person decides which words are sent
            unclear.append(body.question)
            name, text, chunks = "none", ASK_BACK, []
        elif not body.web:
            name, read_docs = " + ".join(sorted(used_models)) or "none", text != nothing
            t.data["docs"] = docs
            t.data["open"] = re.findall(rf"^\d+\. (.+)\n(?:{re.escape(NOT_COVERED)}|{re.escape(NO_PART)})", text, re.MULTILINE)
        else:
            texts = [librarian.titled(c) for c in chunks]
            text = reply(models.Model("", ""), question, texts, nothing, lookup, ask_public, ask_docs, asked=list(mine) or [n.ask for n in needs], may=own_words_ok)
            name = " + ".join(sorted(used_models)) or models.route(label).name  # web text never loosens the label
            t.data["docs"] = docs
            t.data["open"] = re.findall(rf"^\d+\. (.+)\n(?:{re.escape(NOT_COVERED)}|{re.escape(NO_PART)})", text, re.MULTILINE)
            if held["names"]:
                first = ASK_WORDS if held["names"] == held["searches"] else ASK_NAME
                text = first if text == nothing else f"{text}\n\n{first}"
            elif text == nothing and not found:
                text = ONLY_US if inner and not unclear else (KEPT_IN if from_answers or chunks else ASK_BACK) if unclear else WEB_EMPTY if looked else (NOT_SENT if full_access else NO_ACCESS) if body.web else text
            elif unclear and chunks:
                text += f"\n\n{KEPT_IN}"
        if found_chunks and not {c["container_id"] for c in found_chunks} <= set(permissions.containers(who.person)):
            # a right ended while the model was writing
            text, label, chunks, found_chunks, unclear, read_docs = NO_ACCESS, "public", [], [], [], False
            held["names"].clear()
        t.data["kept"] = unclear
        refused = text == NO_ACCESS
        t.data["outcome"] = "refused" if refused else "asked back, because the search needed words that may be confidential" if text in (ASK_BACK, KEPT_IN) else "asked before sending a name" if held["names"] else "not found" if text in EMPTY else "answered"
        if refused and not who.person.startswith("demo-") and sum(x.get("outcome") == "refused" for x in recent(t)) >= 2:
            text = REPEATED  # counts refusals of any kind, so it says nothing about what exists
        if sums:
            text = f"{sums['answer']}\n\n{text}"
        if chat:
            text += f"\n\n{explain(t, earlier)}"
        # with no answer, the first words of what was found shape the suggestions, so those texts count as used
        hinted = found_chunks if text in EMPTY and text != NO_ACCESS else []
        store.note_reads(who.person, who.agent, hinted)
        with t.step("audit"):
            used = [*(read | {c["chunk_id"]: c for c in hinted}).values()] + [{"chunk_id": f"web:{url}", "label": "public"} for url in found]
            store.record(request_id, who.person, who.agent, used, " + ".join([name, *sorted(web_models - {name})]),
                         action=f"answer:{hashlib.sha256(json.dumps([typed, text]).encode()).hexdigest()}")  # proves later what was asked and said
        t.data.update(request_id=request_id, label=label, model=name)
        sources = [{"chunk_id": c["chunk_id"], "doc_id": c["doc_id"], "name": redwood.name_of(c["doc_id"], c.get("container_id", ""), c.get("title") or c["text"])}
                   for c in chunks if read_docs and (not docs or c["doc_id"] in docs)]
        out: dict = {"request_id": request_id, "answer": text, "label": label, "model": name, "sources": sources,
               "understood": question, "ai_generated": bool(read_docs or web_models)}
        if text in EMPTY and text != NO_ACCESS:
            out["suggestions"] = suggestions(body, list(dict.fromkeys(" ".join(librarian.titled(c).split())[:80] for c in found_chunks))[:8])
        if held["names"]:
            out["confirm"] = held
        if not full_access:
            # after the answer is made, and never part of it
            fetch.afterwards.submit(note_attempt, inside, allowed, only, t)
        if body.web:
            out["web_sources"] = sums.get("web_sources", []) + [{"url": w["url"], "title": w["title"]} for w in found.values()]
            out["web_models"] = sorted(web_models)
            if unclear:
                named = [text[:400]] if chunks else [" ".join(e.answer[:400] for e in body.history)] if from_answers else []
                out["suggestions"] = name_it(unclear, named[0]) if named and KEPT_IN in text else suggestions(body)
        return out
    except Stopped:
        t.data["outcome"] = "stopped"
        t.data["request_id"] = refuse("stopped", who.person, who.agent, read=list(read.values()))
        raise HTTPException(409, "stopped", {"request-id": t.data["request_id"]}) from None
    except Exception:
        if read:  # a model had these before it failed
            refuse("failed", who.person, who.agent, read=list(read.values()))
        raise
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
