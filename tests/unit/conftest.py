"""The older tests ask as "web" (test_pages) or "agent" (test_web) and mean the person at the web page."""
import pytest

from need2know import app, auth

app.store.pool.timeout = 0.1  # there is no database here; work beside an answer would wait 5 seconds for it


@pytest.fixture(autouse=True)
def person_at_the_page(request, monkeypatch):
    if name := {"test_pages": "web", "test_web": "agent"}.get(request.module.__name__):
        monkeypatch.setattr(auth, "WEB_CLIENT", name)
        monkeypatch.setattr(app.store, "note_reads", lambda *a: None)
