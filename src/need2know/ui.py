"""Everything only the web pages use: admin, demo, traces, metrics, the API list."""
import os
import re
import threading
import uuid
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Request
from pydantic import Field

from need2know import embed, extract, mail, metrics, redwood, samples, settings, trace
from need2know.access import AUDIENCES, can_see
from need2know.adapters.enterprise_rag import split
from need2know.auth import is_person
from need2know.keycloak import ROLES, Keycloak
from need2know.store import digest

# usernames that already hold grants in the benchmark or the demo, so a new account must not take them
RESERVED = re.compile(r"^(auditor$|emp-|demo-|service-account)")
PERSONAS = {"demo-staff": frozenset(), "demo-privileged": frozenset({"privileged"})}
DEMO = frozenset(f"demo:{a}" for a in AUDIENCES)
MAX_FILE = 5_000_000


class NewUser(settings.Input):
    username: str = Field(pattern=r"^[a-z][a-z0-9._-]{1,30}$")
    password: str = Field(min_length=8, max_length=100)
    roles: set[Literal["admin", "privileged", "sales", "demo"]] = Field(set())
    sources: set[str] = Field(set())  # beyond what the roles give


class Extra(settings.Input):
    sources: set[str]


class Roles(settings.Input):
    roles: set[Literal["admin", "privileged", "sales", "demo"]]


class Bump(settings.Input):
    role: Literal["privileged", "sales"]
    minutes: int = Field(ge=1, le=1440)


class NewSource(settings.Input):
    name: str = Field(pattern=r"^[a-z][a-z0-9-]{1,40}$")
    audience: Literal["everyone", "sales", "privileged"]


class SampleSet(settings.Input):
    name: str


class DemoQuestion(settings.Input):
    persona: Literal["staff", "privileged"]
    question: str = Field(min_length=1, max_length=4_000)
    web: bool = False
    history: list[dict] = Field([], max_length=10)
    names_ok: list[str] = Field([], max_length=50)


def router(core) -> APIRouter:
    """`core` is the gateway module, so the pages use the very same checks and answer path."""
    def person_only(who: Annotated[tuple, Depends(core.identify)]) -> None:
        """An agent with an admin's token must not get at everyone's traces, or approve what it proposed."""
        if not is_person(who[0]):
            core.refuse("not_a_person", who[0].person, who[0].agent)
            raise HTTPException(403, "only for the person, signed in on the web page")

    api = APIRouter(prefix="/ui", dependencies=[Depends(person_only)])
    kc = Keycloak(os.environ.get("KC_URL", ""), os.environ.get("KC_ADMIN_SECRET", ""))
    Who = Annotated[tuple, Depends(core.identify)]

    def holds(who, wanted: set[str]) -> frozenset[str]:
        """The wanted roles in the token and in Keycloak now: a token keeps a role for up to an hour after it was taken away."""
        roles = who[1] & wanted
        # without a login service no token carries roles, so there is nobody to ask
        return roles if not roles or core.jwks is None else roles & kc.roles_now(who[0].person)

    def roles_or_none(who) -> frozenset[str]:
        """For what must work without Keycloak too: then nobody has a special role."""
        try:
            return holds(who, set(ROLES))
        except core.Unavailable:
            return frozenset()

    api.roles_or_none = roles_or_none  # type: ignore[attr-defined]

    def admin(who: Who):
        if not holds(who, {"admin"}):
            core.refuse("not_admin", who[0].person, who[0].agent)
            raise HTTPException(403, "admins only")
        return who[0]

    Admin = Annotated[Any, Depends(admin)]

    def demo_viewer(who: Who):
        """The demo can show the privileged view, so only admins and people with the demo role may open it."""
        if not holds(who, {"admin", "demo"}):
            core.refuse("not_demo", who[0].person, who[0].agent)
            raise HTTPException(403, "you do not have access to the demo")
        return who[0]

    def insider(who: Who):
        """Metrics, traces and the API page are for admins and privileged people only."""
        if not holds(who, {"admin", "privileged"}):
            core.refuse("not_insider", who[0].person, who[0].agent)
            raise HTTPException(403, "admins and privileged users only")
        return who[0]

    def mine(who) -> str | None:
        """Whose questions this person may look at: an admin everybody's (None), others their own."""
        return None if holds(who, {"admin"}) else who[0].person

    Insider = Annotated[Any, Depends(insider)]
    Viewer = Annotated[Any, Depends(demo_viewer)]

    def log(who, action: str) -> None:
        core.store.record(str(uuid.uuid4()), who.person, who.agent, [], f"admin:{action}"[:200])

    def sources() -> list[dict]:
        return core.store.rows("SELECT name, container, audience, label FROM sources ORDER BY name")

    def source(name: str) -> dict:
        for s in sources():
            if s["name"] == name:
                return s
        raise HTTPException(404, "no such data source")

    def extra(person: str) -> set[str]:
        """Sources an admin gave this person by name, beyond their roles."""
        return {r["source"] for r in core.store.rows("SELECT source FROM extra_access WHERE person = %s", (person,))}

    def set_extra(person: str, names: set[str]) -> None:
        core.store.run("DELETE FROM extra_access WHERE person = %s", (person,))
        for name in sorted(names):
            core.store.run("INSERT INTO extra_access (person, source) VALUES (%s, %s)", (person, name))

    def forget(person: str) -> None:
        """Nothing of this name may be left for the next person who gets it: rights first, then e-mails and what was read."""
        for c in {*core.permissions.containers(person), *(s["container"] for s in sources())}:
            core.permissions.revoke(person, c)
        set_extra(person, set())
        core.store.run("DELETE FROM actions WHERE person = %s", (person,))
        core.store.run("DELETE FROM reads WHERE person = %s", (person,))

    def known_sources(names: set[str]) -> None:
        if names - {s["name"] for s in sources()}:
            raise HTTPException(400, "no such data source")

    def sync(person: str, roles, keep_temporary: bool = False) -> None:
        named = extra(person)
        running = {c for c, end in core.permissions.ends(person).items()
                   if datetime.fromisoformat(end) > datetime.now(UTC)} if keep_temporary else set()
        for s in sources():
            if can_see(frozenset(roles), s["audience"]) or s["name"] in named:
                core.permissions.grant(person, s["container"], None)
            elif s["container"] not in running:  # temporary access ends by itself, not by a restart
                core.permissions.revoke(person, s["container"])

    def access(person: str) -> list[dict]:
        """What this person can read right now, as OpenFGA answers it."""
        known = {s["container"]: s for s in sources()}
        ends = core.permissions.ends(person)
        allowed = sorted(core.permissions.containers(person))
        docs = core.store.rows("SELECT DISTINCT container_id, doc_id FROM chunks WHERE container_id = ANY(%s)"
                               " ORDER BY doc_id", ([c for c in allowed if c in known],))
        return [{"name": known[c]["name"] if c in known else c, "until": ends.get(c),
                 "audience": known[c]["audience"] if c in known else None,
                 "documents": [d["doc_id"] for d in docs if d["container_id"] == c]} for c in allowed]

    def recent_traces(person: str | None) -> list[dict]:
        """Recent requests with their audit records: of one person, or of everyone. Questions and file names of others are for admins."""
        found = core.store.rows("SELECT n, at, data - 'flame' AS data FROM traces WHERE %(p)s::text IS NULL OR data->>'person' = %(p)s OR data->>'agent' = 'demo:' || %(p)s"
                                " ORDER BY n DESC LIMIT 100", {"p": person})
        audit = core.store.rows("SELECT * FROM audit_log WHERE request_id = ANY(%s) ORDER BY n",
                                ([t["data"].get("request_id", "") for t in found],))
        return [{**t, "audit": [{**a, "intact": digest(a) == a["hash"]} for a in audit
                                if a["request_id"] == t["data"].get("request_id")]} for t in found]

    def checked(call, *args):
        try:
            return call(*args)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None

    def big() -> bool:
        return core.store.setting("demo_big") is True

    def reads(persona: str) -> list[str]:
        """The audiences a demo role may read, from its role. What is searched is still what OpenFGA allows."""
        return [a for a in AUDIENCES if can_see(PERSONAS[f"demo-{persona}"], a)]

    def big_sync() -> None:
        redwood.sync(core.store, core.permissions, {f"demo-{p}": tuple(reads(p)) for p in ("staff", "privileged")})

    changing = threading.RLock()  # a sync works from a list read at its start, and must not give back a right taken away meanwhile

    def sync_people() -> list[dict]:
        """Rights follow what Keycloak says now, also if a role was taken or a person disabled there and not on this page."""
        with changing:
            users = kc.users()
            for u in users:
                if u.get("enabled", True):
                    sync(u["username"], u["roles"], keep_temporary=True)
                else:
                    for c in core.permissions.containers(u["username"]):
                        core.permissions.revoke(u["username"], c)
            return users

    api.sync_people = sync_people  # type: ignore[attr-defined]

    def sync_all() -> int:
        users = sync_people()
        for person, roles in PERSONAS.items():
            sync(person, roles)
        if big():
            big_sync()
        if not core.store.rows("SELECT 1 FROM chunks WHERE container_id = ANY(%s) LIMIT 1", (list(DEMO),)):
            load_samples(samples.FIRST)
        if not core.store.rows("SELECT 1 FROM addresses LIMIT 1"):  # once there are any, the list is the admin's
            for u in users:
                core.store.run("INSERT INTO addresses VALUES (%s, %s, false)", (f"{u['username']}@example.com", u["username"]))
        return len(users)

    api.sync_all = sync_all  # type: ignore[attr-defined]

    @api.get("/me")
    def me(who: Who):
        return {"person": who[0].person, "roles": sorted(who[1] & set(ROLES))}

    @api.get("/trace/{trace_id}")
    def my_trace(trace_id: str, who: Who):
        return trace.live.get((who[0].person, trace_id), {"steps": [], "done": False})

    @api.post("/stop/{trace_id}", status_code=204)
    def stop(trace_id: str, who: Who):
        """Stop your own running request before its next step."""
        if run := trace.live.get((who[0].person, trace_id)):
            run["stop"] = True

    @api.get("/metrics")
    def numbers(who: Insider):
        recent = core.store.rows(
            "SELECT count(*) AS requests, coalesce(round(avg((data->>'ms')::numeric)), 0)::int AS average_ms,"
            " count(*) FILTER (WHERE (data->>'failed')::boolean) AS failed FROM traces"
            " WHERE at > now() - interval '1 hour'")[0]
        return {**(metrics.history[-1] if metrics.history else metrics.machine()), "last_hour": recent}

    @api.get("/metrics/history")
    def past_numbers(who: Insider):
        """The last hour: machine samples, questions per 5 minutes, average time per step."""
        return {"machine": list(metrics.history),
                "requests": core.store.rows(
                    "SELECT extract(epoch FROM date_bin('5 minutes', at, 'epoch'))::int AS at, count(*) AS requests,"
                    " count(*) FILTER (WHERE (data->>'failed')::boolean) AS failed,"
                    " round(avg((data->>'ms')::numeric))::int AS average_ms,"
                    " max((data->>'ms')::numeric)::int AS slowest_ms"
                    " FROM traces WHERE at > now() - interval '1 hour' GROUP BY 1 ORDER BY 1"),
                "steps": core.store.rows(
                    "SELECT s->>'step' AS step, count(*) AS runs, round(avg((s->>'ms')::numeric))::int AS average_ms"
                    " FROM traces, jsonb_array_elements(data->'steps') s"
                    " WHERE at > now() - interval '1 hour' GROUP BY 1")}

    @api.get("/access")
    def my_access(who: Who):
        return access(who[0].person)

    @api.get("/traces")
    def all_traces(who: Who, _: Insider):
        return recent_traces(mine(who))

    @api.get("/traces/{number}/runs")
    def runs(number: int, who: Who, _: Insider):
        """This answer and other runs of the same question by the same person, newest first, to compare what they took."""
        return core.store.rows("SELECT t.n, t.at, t.data->'ms' AS ms, t.data->'version' AS version, t.data->'steps' AS steps, t.data->'calls' AS calls,"
                               " t.data->'cpu_ms' AS cpu_ms, t.data->'flame' AS flame FROM traces t JOIN traces one ON one.n = %s AND t.at > one.at - interval '30 days'"
                               " AND t.data->>'question' = one.data->>'question' AND t.data->>'person' = one.data->>'person'"
                               " AND t.data->>'agent' = one.data->>'agent' AND (%s::text IS NULL OR one.data->>'person' = %s OR one.data->>'agent' = 'demo:' || %s)"
                               " ORDER BY t.n = one.n DESC, t.n DESC LIMIT 20", (number, *[mine(who)] * 3))

    @api.get("/api")
    def api_list(who: Insider, request: Request):
        spec = request.app.openapi()
        return [{"method": method.upper(), "path": path, "about": op.get("description", ""),
                 "body": _fields(spec, op)}
                for path, ops in spec["paths"].items() if not path.startswith("/ui") and path != "/"
                for method, op in ops.items()]

    # what the chosen persona may not read is not sent at all, also not to an admin who plays an employee
    @api.get("/demo/data")
    def demo_data(who: Viewer, persona: Literal["staff", "privileged"] = "staff"):
        if big():  # a few examples for each shelf
            open_to = [c for c, a in redwood.containers(core.store).items() if a in reads(persona)]
            examples = [d for a in reads(persona) for d in list(dict.fromkeys(q["doc_id"] for q in redwood.questions() if q["audience"] == a))[:4]]
            return redwood.documents(core.store, examples, open_to)
        rows = core.store.rows("SELECT container_id, doc_id, text FROM chunks WHERE container_id = ANY(%s)"
                               " ORDER BY container_id, doc_id, chunk_id", ([f"demo:{a}" for a in reads(persona)],))
        return [{"audience": r["container_id"].split(":")[1], "doc_id": r["doc_id"], "name": r["doc_id"], "text": r["text"]} for r in rows]

    @api.get("/demo/access")
    def demo_access(who: Viewer):
        if big():
            where = redwood.containers(core.store)
            return {p.removeprefix("demo-"): sorted({where[c] for c in core.permissions.containers(p) if c in where}, key=AUDIENCES.index) for p in PERSONAS}
        return {p.removeprefix("demo-"): [a["audience"] for a in access(p) if a["audience"]] for p in PERSONAS}

    @api.post("/demo/ask")
    def demo_ask(body: DemoQuestion, viewer: Viewer, x_trace_id: Annotated[str, Header()] = ""):
        """Ask as a sample persona. It can only ever reach the sample documents, whatever it was granted."""
        persona = core.Caller(f"demo-{body.persona}", f"demo:{viewer.person}")
        question = checked(lambda: core.Question(question=body.question, web=body.web, history=body.history, names_ok=body.names_ok))
        company = redwood.containers(core.store) if big() else {c: c.split(":")[1] for c in DEMO}
        t = trace.Trace(viewer.person, persona.person, body.question, x_trace_id)  # last: run() is what finishes it
        out = core.run(question, persona, t, only=frozenset(company), full_access=body.persona == "privileged")
        if big():  # the page shows the folders it used, which are among the documents this persona may read
            shown = {d["doc_id"]: d for d in redwood.documents(core.store, [s["doc_id"] for s in out["sources"]], core.permissions.containers(persona.person))}
            out["sources"] = [{**s, **shown.get(s["doc_id"], {})} for s in out["sources"]]
        return out

    @api.get("/admin/users")
    def users(who: Admin):
        # shortcut: two OpenFGA calls per user; page this list past a few hundred users
        return [{**u, "access": access(u["username"]), "extra": sorted(extra(u["username"]))} for u in kc.users()]

    @api.post("/admin/users", status_code=201)
    def add_user(body: NewUser, who: Admin):
        with changing:
            if RESERVED.match(body.username):
                raise HTTPException(400, "that name is reserved")
            known_sources(body.sources)
            log(who, f"create_user:{body.username}:{','.join(sorted(body.roles))}:{','.join(sorted(body.sources))}")
            checked(kc.create, body.username, body.password)
            forget(body.username)
            set_extra(body.username, body.sources)
            kc.set_roles(kc.find(body.username), set(body.roles))
            sync(body.username, body.roles)

    @api.put("/admin/users/{username}/sources")
    def change_sources(username: str, body: Extra, who: Admin):
        """Data sources for this one person, beyond what the roles give."""
        with changing:
            user = checked(kc.find, username)
            known_sources(body.sources)
            log(who, f"sources:{username}:{','.join(sorted(body.sources))}")
            set_extra(username, body.sources)
            sync(username, user["roles"], keep_temporary=True)

    @api.put("/admin/users/{username}/roles")
    def change_roles(username: str, body: Roles, who: Admin):
        with changing:
            user = checked(kc.find, username)
            if username == who.person and "admin" not in body.roles:
                raise HTTPException(400, "you cannot remove your own admin role")
            log(who, f"roles:{username}:{','.join(sorted(body.roles))}")
            sync(username, set(body.roles) & set(user["roles"]))  # what is taken away goes first: if a part fails now, nobody reads too much
            kc.set_roles(user, set(body.roles))
            sync(username, body.roles)

    @api.post("/admin/users/{username}/bump")
    def bump(username: str, body: Bump, who: Admin):
        """Extra reading rights that end by themselves. OpenFGA enforces the end time."""
        have = frozenset(checked(kc.find, username)["roles"])
        until = datetime.now(UTC) + timedelta(minutes=body.minutes)
        added = [s for s in sources()
                 if can_see(have | {body.role}, s["audience"]) and not can_see(have, s["audience"])
                 and s["name"] not in extra(username)]  # a temporary grant would replace the lasting one
        log(who, f"bump:{username}:{body.role}:{body.minutes}m")
        for s in added:
            core.permissions.grant(username, s["container"], until)
        return {"sources": [s["name"] for s in added], "until": until.isoformat()}

    @api.delete("/admin/users/{username}")
    def remove_user(username: str, who: Admin):
        with changing:
            if username == who.person:
                raise HTTPException(400, "you cannot delete yourself")
            user = checked(kc.find, username)
            log(who, f"delete_user:{username}")
            forget(username)
            kc.delete(user)

    @api.get("/admin/sources")
    def list_sources(who: Admin):
        docs = core.store.rows("SELECT container_id, doc_id, count(*) AS chunks FROM chunks"
                               " WHERE container_id = ANY(%s) GROUP BY 1, 2 ORDER BY 2",
                               ([s["container"] for s in sources()],))
        return [{**s, "documents": [d["doc_id"] for d in docs if d["container_id"] == s["container"]]}
                for s in sources()]

    @api.post("/admin/sources", status_code=201)
    def add_source(body: NewSource, who: Admin):
        if any(s["name"] == body.name for s in sources()):
            raise HTTPException(400, "that data source already exists")
        label = "restricted" if body.audience == "privileged" else "internal"
        core.store.run("INSERT INTO sources (name, container, audience, label) VALUES (%s, %s, %s, %s)",
                       (body.name, f"src:{body.name}", body.audience, label))
        sync_all()
        log(who, f"add_source:{body.name}:{body.audience}")

    @api.delete("/admin/sources/{name}")
    def remove_source(name: str, who: Admin):
        s = source(name)
        for u in kc.users():
            core.permissions.revoke(u["username"], s["container"])
        for person in PERSONAS:
            core.permissions.revoke(person, s["container"])
        core.store.run("DELETE FROM chunks WHERE container_id = %s", (s["container"],))
        core.store.run("DELETE FROM sources WHERE name = %s", (name,))
        core.store.run("DELETE FROM extra_access WHERE source = %s", (name,))
        log(who, f"delete_source:{name}")

    @api.post("/admin/sources/{name}/documents", status_code=201)
    def add_document(name: str, filename: str, data: Annotated[bytes, Body(media_type="application/octet-stream")],
                     who: Admin):
        s = source(name)
        if not re.fullmatch(r"[^/\\\x00]{1,120}", filename):
            raise HTTPException(400, "bad file name")
        if len(data) > MAX_FILE:
            raise HTTPException(413, "files up to 5 MB")
        pieces = split(checked(extract.text_of, filename, data))
        rows = [{"chunk_id": f"{s['container']}/{filename}#{i}", "doc_id": filename, "container_id": s["container"],
                 "label": s["label"], "source_type": "upload", "created_at": datetime.now(UTC), "text": piece,
                 "embedding": embed.passage(piece)} for i, piece in enumerate(pieces)]
        log(who, f"add_document:{name}/{filename}")
        core.store.replace(s["container"], filename, rows)
        return {"chunks": len(rows)}

    @api.delete("/admin/sources/{name}/documents")
    def remove_document(name: str, filename: str, who: Admin):
        s, filename = source(name), filename.replace("\0", "\ufffd")
        core.store.run("DELETE FROM chunks WHERE container_id = %s AND doc_id = %s", (s["container"], filename))
        log(who, f"delete_document:{name}/{filename}")

    @api.get("/admin/profiles")
    def profiles(who: Admin):
        """Recordings of deploy/profile_check.py for the flame graph, oldest first. They hold function names, no questions."""
        return [r["value"] for r in core.store.rows("SELECT value FROM settings WHERE starts_with(key, 'profile:') ORDER BY value->>'at'")]

    @api.get("/admin/audit")
    def audit(who: Admin):
        """The newest entries, and whether the whole log is unchanged."""
        return {"intact": core.store.audit_intact(),
                "total": core.store.rows("SELECT count(*) AS n FROM audit_log")[0]["n"],
                "rows": core.store.rows("SELECT n, created_at, person, agent, model_version, refused, action,"
                                        " jsonb_array_length(chunk_ids) AS chunks FROM audit_log"
                                        " ORDER BY n DESC LIMIT 200")}

    @api.get("/demo/sets")
    def demo_sets(who: Viewer, persona: Literal["staff", "privileged"] = "staff"):
        now = core.store.setting("demo_set") or samples.FIRST
        sets = [{"name": n, "title": s["title"], "about": s["about"], "documents": sum(map(len, s["docs"].values()))} for n, s in samples.SETS.items()]
        count, asked = redwood.counts(core.store), redwood.questions()
        if asked and sum(count.values()):
            sets.insert(0, {"name": redwood.NAME, "title": redwood.TITLE, "about": redwood.ABOUT, "documents": sum(count.values())})
        if big():
            now, secret = redwood.NAME, next((q["question"] for q in asked if q.get("secret")), "")
        else:
            secret, count = samples.SETS[now]["ask"][-1][1], {a: len(d) for a, d in samples.SETS[now]["docs"].items()}
            asked = [{**q, "name": q["doc_id"]} for q in sample_questions(now)]
        return {"current": now, "secret": secret, "counts": {a: count[a] for a in reads(persona)}, "sets": sets,
                "questions": [{k: q[k] for k in ("audience", "question", "doc_id", "name")} for q in asked if q["audience"] in reads(persona)]}

    @api.get("/starters")
    def starters(who: Who):
        """Example questions this person can get an answer to."""
        now = core.store.setting("demo_set") or samples.FIRST
        roles = roles_or_none(who)
        return [q for audience, q in samples.SETS[now]["ask"] if can_see(roles, audience)]

    def load_samples(name: str) -> int:
        rows = [{**c, "embedding": embed.passage(c["text"])} for c in samples.chunks(name)]
        core.store.swap_samples(list(DEMO), rows, name)
        return len(rows)

    @api.post("/admin/demo/load")
    def change_samples(body: SampleSet, who: Admin):
        """Swap the sample company. Only the built-in samples are replaced; documents people added stay."""
        if body.name == redwood.NAME:  # these documents stay loaded, the demo only turns to them
            count = sum(redwood.counts(core.store).values())
            if not count:
                raise HTTPException(400, "the documents of Redwood are not loaded, see need2know/adapters/enterprise_rag.py")
            big_sync()
        elif body.name in samples.SETS:
            count = load_samples(body.name)
        else:
            raise HTTPException(400, "no such sample set")
        core.store.set_setting("demo_big", body.name == redwood.NAME)
        log(who, f"load_samples:{body.name}")
        return {"documents": count}

    @api.get("/admin/attempts")
    def attempts(who: Admin, demo: bool = True):
        """Questions about documents the person may not read, kept 90 days: 300 of them, those not reviewed first, each with
        the counts of all. `demo`: also those from the Live demo page, where people only play a role."""
        return core.store.rows("SELECT n AS id, at, person, agent, question, documents, reviewed_by, count(*) OVER () AS total,"
                               " count(*) FILTER (WHERE reviewed_by IS NULL) OVER () AS waiting, count(*) OVER (PARTITION BY person) AS by_person,"
                               " count(*) FILTER (WHERE reviewed_by IS NULL) OVER (PARTITION BY person) AS by_person_waiting"
                               " FROM attempts WHERE %s OR agent <> ALL(%s) ORDER BY reviewed_by IS NOT NULL, n DESC LIMIT 300", (demo, list(PERSONAS)))

    @api.post("/admin/attempts/{number}/review")
    def review_attempt(number: int, who: Admin):
        core.store.run("UPDATE attempts SET reviewed_by = %s WHERE n = %s", (who.person, number))
        log(who, f"review_attempt:{number}")
        return {"ok": True}

    @api.get("/admin/addresses")
    def addresses(who: Admin):
        return {"real": os.environ.get("EMAIL_SEND") == "smtp", "addresses": core.store.rows("SELECT * FROM addresses ORDER BY address")}

    @api.post("/admin/addresses", status_code=201)
    def add_address(body: mail.Known, who: Admin):
        core.mails.keep(body, who)

    @api.delete("/admin/addresses/{address}")
    def remove_address(address: str, who: Admin):
        core.mails.forget(address.lower(), who)

    @api.get("/admin/settings")
    def get_settings(who: Admin):
        return {"values": settings.current, "countries": settings.COUNTRIES, "languages": settings.LANGUAGES}

    @api.put("/admin/settings")
    def set_settings(body: settings.Settings, who: Admin):
        """Defaults used for every question: place, time zone, language, currency."""
        core.store.set_setting("defaults", body.model_dump())
        settings.use(body)
        log(who, f"settings:{body.city},{body.country},{body.timezone}")

    @api.api_route("/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
    def nothing_here(path: str):
        """Last, so that an agent is refused below /ui/ whether a page exists or not."""
        raise HTTPException(404, "Not Found")

    return api


@lru_cache
def sample_questions(name: str) -> list[dict]:
    """The sample questions with the document that answers each."""
    chosen = samples.SETS[name]
    out = []
    for audience, question in chosen["ask"]:
        docs = chosen["docs"][audience]
        scores = embed.scores(question, list(docs.values()))
        out.append({"audience": audience, "question": question, "doc_id": list(docs)[scores.index(max(scores))]})
    return out + [{"audience": audience, "question": question, "doc_id": doc_id}
                  for audience, docs in chosen["docs"].items() for doc_id in docs for question in samples.MORE[doc_id]]


def _fields(spec: dict, op: dict) -> list[str]:
    schema = op.get("requestBody", {}).get("content", {}).get("application/json", {}).get("schema", {})
    if "$ref" in schema:
        schema = spec["components"]["schemas"][schema["$ref"].split("/")[-1]]
    required = schema.get("required", [])
    return [name if name in required else f"{name} (optional)" for name in schema.get("properties", {})]
