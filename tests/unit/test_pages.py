import io
import re
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from need2know import app, extract, ui
from need2know.auth import Caller


def test_docx_and_text_files_are_read():
    buf = io.BytesIO()
    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", f'<d xmlns:w="{ns}"><w:p><w:t>Hello </w:t><w:t>there</w:t></w:p></d>')
    assert extract.text_of("a.DOCX", buf.getvalue()) == "Hello there"
    assert extract.text_of("a.md", b"# Title") == "# Title"


@pytest.mark.parametrize("name, data", [("a.exe", b"x"), ("a.pdf", b"not a pdf"), ("a.docx", b"no"), ("a.txt", b" "),
                                        ("a.txt", "Übergabe".encode("latin-1"))])
def test_unreadable_files_are_refused(name, data):
    with pytest.raises(ValueError):
        extract.text_of(name, data)


@pytest.fixture
def quiet(monkeypatch):
    for name in ("record", "save_trace"):
        monkeypatch.setattr(app.store, name, lambda *a, **k: None)
    monkeypatch.setattr(app.store, "setting", lambda key: None)


def test_admin_pages_refuse_everyone_else(monkeypatch, quiet):
    app.app.dependency_overrides[app.identify] = lambda: (Caller("sam", "web"), frozenset({"sales", "privileged"}))
    try:
        http = TestClient(app.app)
        for call in (http.get("/ui/admin/users"), http.get("/ui/admin/audit"), http.delete("/ui/admin/users/eva")):
            assert call.status_code == 403
    finally:
        app.app.dependency_overrides.clear()


def test_demo_persona_never_searches_outside_the_samples(monkeypatch, quiet):
    searched = []
    monkeypatch.setattr(app.permissions, "containers", lambda person: ["demo:everyone", "src:real", "slack:#x"])
    monkeypatch.setattr(app.embed, "query", lambda text: "[0]")
    monkeypatch.setattr(app.store, "search", lambda q, v, containers, limit: searched.extend(containers) or [])
    app.app.dependency_overrides[app.identify] = lambda: (Caller("sam", "web"), frozenset({"demo"}))
    try:
        out = TestClient(app.app).post("/ui/demo/ask", json={"persona": "staff", "question": "q"}).json()
    finally:
        app.app.dependency_overrides.clear()
    assert searched == ["demo:everyone"] and out["answer"] == app.NO_ACCESS


def test_metrics_traces_and_api_are_for_admins_and_privileged(monkeypatch, quiet):
    monkeypatch.setattr(app.store, "rows", lambda *a: [])
    paths = ("/ui/traces", "/ui/traces/1/runs", "/ui/api", "/ui/metrics/history")
    try:
        for roles, status in (((), 403), (("sales", "demo"), 403), (("privileged",), 200), (("admin",), 200)):
            app.app.dependency_overrides[app.identify] = lambda roles=roles: (Caller("sam", "web"), frozenset(roles))
            http = TestClient(app.app)
            assert [http.get(p).status_code for p in paths] == [status] * len(paths), roles
            if "admin" not in roles:
                assert http.get("/ui/admin/audit").status_code == 403
                assert http.get("/ui/admin/profiles").status_code == 403
                assert http.post("/ui/admin/demo/load", json={"name": "solar"}).status_code == 403
                assert http.put("/ui/admin/settings", json={}).status_code == 403
    finally:
        app.app.dependency_overrides.clear()


def test_shown_access_names_sources_and_end_times(monkeypatch, quiet):
    monkeypatch.setattr(app.store, "rows", lambda sql, *a: [{"container_id": "src:deals", "doc_id": "plan"}] if "chunks" in sql
                        else [{"name": "deals", "container": "src:deals", "audience": "sales", "label": "internal"}])
    monkeypatch.setattr(app.permissions, "containers", lambda person: ["src:deals"])
    # an ended grant is still stored in OpenFGA; it must not be shown as access
    monkeypatch.setattr(app.permissions, "ends", lambda person: {"src:deals": "2030-01-01", "src:old": "2020-01-01"})
    app.app.dependency_overrides[app.identify] = lambda: (Caller("eva", "web"), frozenset())
    try:
        out = TestClient(app.app).get("/ui/access").json()
    finally:
        app.app.dependency_overrides.clear()
    assert out == [{"name": "deals", "until": "2030-01-01", "audience": "sales", "documents": ["plan"]}]


def test_demo_needs_the_demo_role(quiet):
    for roles, status in ((frozenset({"sales", "privileged"}), 403), (frozenset(), 403)):
        app.app.dependency_overrides[app.identify] = lambda roles=roles: (Caller("sara", "web"), roles)
        try:
            http = TestClient(app.app)
            for call in (http.get("/ui/demo/data"), http.get("/ui/demo/access"),
                         http.post("/ui/demo/ask", json={"persona": "staff", "question": "q"})):
                assert call.status_code == status
        finally:
            app.app.dependency_overrides.clear()


def test_a_restart_keeps_named_and_temporary_access_but_not_ended_access(monkeypatch, quiet):
    names = {"deals": "sales", "board": "privileged", "old": "privileged", "hr": "privileged"}
    granted, revoked = [], []

    def rows(sql, *a):
        if "extra_access" in sql:
            return [{"source": "deals"}] if a[0] == ("max",) else []
        return [{"name": n, "container": f"src:{n}", "audience": x, "label": "internal"} for n, x in names.items()] if "sources" in sql else [1]
    monkeypatch.setattr(app.store, "rows", rows)
    monkeypatch.setattr("need2know.keycloak.Keycloak.users", lambda self: [{"username": "max", "roles": []}])
    monkeypatch.setattr(app.permissions, "ends", lambda person: {"src:board": "2099-01-01T00:00:00Z", "src:old": "2020-01-01T00:00:00Z"} if person == "max" else {})
    monkeypatch.setattr(app.permissions, "grant", lambda person, c, until: granted.append((person, c)))
    monkeypatch.setattr(app.permissions, "revoke", lambda person, c: revoked.append((person, c)))
    app.pages.sync_all()
    assert [c for p, c in granted if p == "max"] == ["src:deals"]
    assert [c for p, c in revoked if p == "max"] == ["src:old", "src:hr"]


def test_an_admin_can_mark_an_attempt_as_reviewed(monkeypatch, quiet):
    done = []
    monkeypatch.setattr(app.store, "run", lambda sql, values: done.append(values))
    try:
        for roles, status in ((("privileged",), 403), (("admin",), 200)):
            app.app.dependency_overrides[app.identify] = lambda roles=roles: (Caller("ana", "web"), frozenset(roles))
            assert TestClient(app.app).post("/ui/admin/attempts/7/review").status_code == status
    finally:
        app.app.dependency_overrides.clear()
    assert done == [("ana", 7)]


def test_an_employee_in_the_demo_is_not_sent_locked_documents(monkeypatch, quiet):
    asked = []
    monkeypatch.setattr(app.store, "rows", lambda sql, args=(): asked.append(args[0]) or [])
    monkeypatch.setattr(app.store, "setting", lambda name: "trading")
    monkeypatch.setattr("need2know.embed.scores", lambda q, texts: [0.0] * len(texts))
    app.app.dependency_overrides[app.identify] = lambda: (Caller("sam", "web"), frozenset({"demo"}))
    try:
        http = TestClient(app.app)
        for view in ("", "?persona=staff"):  # without a choice: the one who may read less
            http.get("/ui/demo/data" + view)
            assert asked.pop() == ["demo:everyone"]
            assert {q["audience"] for q in http.get("/ui/demo/sets" + view).json()["questions"]} == {"everyone"}
        http.get("/ui/demo/data?persona=privileged")
        assert set(asked.pop()) == {"demo:everyone", "demo:sales", "demo:privileged"}
        assert http.get("/ui/demo/data?persona=boss").status_code == 422
    finally:
        app.app.dependency_overrides.clear()


def test_stop_ends_only_your_own_run_and_is_recorded(monkeypatch, quiet):
    from need2know.trace import Trace
    refusals, saved, ids = [], [], []
    monkeypatch.setattr(app.store, "record", lambda *a, refused=None, **k: ids.append(a[0]) or refusals.append(refused))
    monkeypatch.setattr(app.store, "save_trace", saved.append)
    monkeypatch.setattr(app.permissions, "containers", lambda person: pytest.fail("ran on after Stop"))
    mine = Trace("sam", "web", "q", "one")
    app.app.dependency_overrides[app.identify] = lambda: (Caller("eva", "web"), frozenset())
    try:
        http = TestClient(app.app)
        assert http.post("/ui/stop/one").status_code == 204 and "stop" not in mine.data
        app.app.dependency_overrides[app.identify] = lambda: (Caller("sam", "web"), frozenset())
        assert http.post("/ui/stop/one").status_code == 204 and mine.data["stop"]
    finally:
        app.app.dependency_overrides.clear()
    with pytest.raises(app.HTTPException) as stopped:
        app.run(app.Question(question="q"), Caller("sam", "web"), mine)
    assert stopped.value.status_code == 409 and refusals == ["stopped"] and mine.data["done"]
    assert saved[0]["request_id"] == ids[0]  # so Traceability finds its record


def test_redwood_shelves_are_locked_unless_listed():
    from need2know.adapters.enterprise_rag import audience_of
    assert audience_of("slack:#general") == "everyone" and audience_of("slack:#sales") == "sales"
    for closed in ("slack:#finance", "slack:#a channel nobody listed", "gmail:group-1", "newsource:group-0", "slack:#"):
        assert audience_of(closed) == "privileged"


def test_the_big_company_gives_an_employee_only_the_open_shelves(monkeypatch, quiet):
    from need2know import redwood
    searched, asked = [], [{"audience": a, "question": f"about {a}?", "doc_id": f"dsid_{a}", "name": a} for a in ("everyone", "privileged")]
    boxes = [{"container_id": c, "n": 3} for c in ("slack:#general", "slack:#sales", "gmail:group-1")]
    monkeypatch.setattr(app.store, "setting", lambda key: True if key == "demo_big" else None)
    monkeypatch.setattr(redwood, "questions", lambda: asked)
    monkeypatch.setattr(app.store, "rows", lambda sql, args=(): boxes if "GROUP BY" in sql or "DISTINCT container_id" in sql else [])
    monkeypatch.setattr(app.permissions, "containers", lambda person: ["slack:#general", "demo:sales", "src:real"])
    monkeypatch.setattr(app.embed, "query", lambda text: "[0]")
    monkeypatch.setattr(app.store, "search", lambda q, v, containers, limit: searched.append(list(containers)) or [])
    monkeypatch.setattr(app, "note_attempt", lambda *a: [])
    app.app.dependency_overrides[app.identify] = lambda: (Caller("sam", "web"), frozenset({"demo"}))
    try:
        http = TestClient(app.app)
        sets = http.get("/ui/demo/sets").json()
        http.post("/ui/demo/ask", json={"persona": "staff", "question": "about privileged?"})
    finally:
        app.app.dependency_overrides.clear()
    assert sets["counts"] == {"everyone": 3} and [q["audience"] for q in sets["questions"]] == ["everyone"]
    assert "gmail" not in str(sets) and searched and all(s == ["slack:#general"] for s in searched)


def test_a_document_gets_a_name_people_can_read():
    from need2know.redwood import name_of
    assert name_of("dsid_1", "slack:#eng", "eng\n\nana: The build broke") == "#eng: ana: The build broke"
    assert name_of("dsid_1", "confluence:group-1", "# ADR-014: Errors\ntext") == "ADR-014: Errors"
    assert name_of("handbook-office", "demo:everyone", "Office: open") == "handbook-office"


def test_a_role_that_was_taken_away_ends_before_the_token_does(monkeypatch, quiet):
    from need2know.keycloak import Keycloak
    held, calls = ["admin"], []

    def keycloak(self, method, path, **kw):
        calls.append(path)
        if held == ["down"]:
            raise app.Unavailable("identity provider")
        if path == "/users":
            assert kw["params"] == {"username": person, "exact": "true"}
            return [{"id": "7", "username": person, "enabled": held != ["disabled"]}]
        return [{"name": r} for r in held]
    monkeypatch.setattr(Keycloak, "_call", keycloak)
    monkeypatch.setattr(app, "jwks", object())  # people sign in through Keycloak
    monkeypatch.setattr(app.store, "rows", lambda *a: [])
    try:
        # a new name each time, because an answer is kept for 10 seconds
        for person, held[:], status in (("a", ["admin"], 200), ("b", [], 403), ("c", ["privileged"], 403), ("d", ["disabled"], 403), ("e", ["down"], 503)):
            app.app.dependency_overrides[app.identify] = lambda person=person: (Caller(person, "web"), frozenset({"admin"}))
            http = TestClient(app.app)
            assert [http.get(p).status_code for p in ("/ui/admin/attempts", "/ui/traces", "/ui/api")] == [status] * 3, person
            if person == "a":
                assert len(calls) == 2  # one look at the person for all three pages
    finally:
        app.app.dependency_overrides.clear()


def test_text_that_cannot_be_stored_is_refused(monkeypatch, quiet):
    monkeypatch.setattr(app.store, "get", lambda chunk_id, containers: None)
    monkeypatch.setattr(app.permissions, "containers", lambda person: [])
    monkeypatch.setattr(app, "run", lambda *a, **k: {"answer": "ok"})
    refused = []
    monkeypatch.setattr(app.store, "record", lambda *a, **k: refused.append(k.get("refused")))
    app.app.dependency_overrides[app.identify] = lambda: (Caller("sam", "web"), frozenset({"admin"}))
    try:
        http = TestClient(app.app)
        for bad in (r"a\u0000b", r"a\ud800b"):
            for path, body in (("/v1/answer", '{"question": "%s"}'), ("/v1/answer", '{"question": "q", "history": [{"question": "q", "answer": "%s"}]}'),
                               ("/v1/search", '{"query": "%s"}'), ("/ui/demo/ask", '{"persona": "staff", "question": "%s"}'),
                               ("/ui/demo/ask", '{"persona": "staff", "question": "q", "history": [{"%s": "q"}]}'), ("/ui/admin/demo/load", '{"name": "%s"}')):
                assert http.post(path, content=body % bad, headers={"Content-Type": "application/json"}).status_code == 422, (path, bad)
        for good in ("two\nlines\tand a tab", "🏖️👩‍🚀 wie viele Urlaubstage?", "छुट्टी कितने दिन की है", "عطلة 休暇"):
            assert http.post("/v1/answer", json={"question": good}).status_code == 200, good
        assert http.get("/v1/chunks/abc%00").status_code == http.get("/v1/chunks/abc").status_code == 404
        assert refused[-2:] == ["not_found:abc\ufffd", "not_found:abc"]
    finally:
        app.app.dependency_overrides.clear()


def test_a_role_that_was_taken_away_counts_nowhere(monkeypatch, quiet):
    from need2know.keycloak import Keycloak
    now, full = {"who": frozenset({"admin"})}, []

    def roles_now(self, person):
        if now["who"] is None:
            raise app.Unavailable("identity provider")
        return now["who"]
    monkeypatch.setattr(Keycloak, "roles_now", roles_now)
    monkeypatch.setattr(app, "jwks", object())
    monkeypatch.setattr(app, "run", lambda *a, full_access, **k: full.append(full_access) or {"answer": "ok"})
    app.app.dependency_overrides[app.identify] = lambda: (Caller("sam", "web"), frozenset({"admin"}))
    try:
        http, starters = TestClient(app.app), []
        for now["who"] in (frozenset({"admin"}), frozenset(), None):  # None: the login service is down
            assert http.post("/v1/answer", json={"question": "q"}).status_code == 200
            starters.append(http.get("/ui/starters").json())
    finally:
        app.app.dependency_overrides.clear()
    assert full == [True, False, False] and len(starters[0]) > len(starters[1]) == len(starters[2]) > 0


def test_the_list_of_attempts_can_leave_out_the_demo(monkeypatch, quiet):
    asked = []
    monkeypatch.setattr(app.store, "rows", lambda sql, args=(): asked.append((sql, args)) or [])
    app.app.dependency_overrides[app.identify] = lambda: (Caller("ana", "web"), frozenset({"admin"}))
    try:
        TestClient(app.app).get("/ui/admin/attempts?demo=false")
        TestClient(app.app).get("/ui/admin/attempts")
    finally:
        app.app.dependency_overrides.clear()
    assert [args for _, args in asked] == [(False, ["demo-staff", "demo-privileged"]), (True, ["demo-staff", "demo-privileged"])]
    assert "count(*) FILTER (WHERE reviewed_by IS NULL) OVER () AS waiting" in asked[0][0]


def test_the_demo_takes_as_many_earlier_questions_as_the_page_sends():
    sent = int(re.search(r"\.slice\(-(\d+)\)\.map\(\(p\) => \(\{ question", (Path(ui.__file__).parent / "static/app.js").read_text("utf-8"))[1])
    ui.DemoQuestion(persona="staff", question="and then?", history=[{"question": "a"}] * sent)
    app.Question(question="and then?", history=[{"question": "a"}] * sent)


def test_a_person_disabled_in_keycloak_loses_all_rights_at_the_next_sync(monkeypatch, quiet):
    granted, revoked = [], []
    monkeypatch.setattr(app.store, "rows", lambda sql, *a: [] if "extra_access" in sql else [{"name": "hr", "container": "src:hr", "audience": "everyone", "label": "internal"}])
    monkeypatch.setattr("need2know.keycloak.Keycloak.users", lambda self: [
        {"username": "gone", "enabled": False, "roles": ["privileged"]}, {"username": "here", "enabled": True, "roles": []}])
    monkeypatch.setattr(app.permissions, "containers", lambda person: ["src:hr", "src:extra"])
    monkeypatch.setattr(app.permissions, "ends", lambda person: {})
    monkeypatch.setattr(app.permissions, "grant", lambda person, c, until: granted.append((person, c)))
    monkeypatch.setattr(app.permissions, "revoke", lambda person, c: revoked.append((person, c)))
    app.pages.sync_people()
    assert granted == [("here", "src:hr")] and revoked == [("gone", "src:hr"), ("gone", "src:extra")]
