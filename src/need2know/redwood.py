"""Redwood, the big demo company: the synthetic documents of EnterpriseRAG-Bench (MIT licence), shown with the permissions
that its adapter generates. The questions are benchmark questions that this app answered correctly, see deploy/redwood_check.py."""
import json
from pathlib import Path

from need2know.access import AUDIENCES
from need2know.adapters.enterprise_rag import audience_of

NAME, TITLE = "redwood", "Redwood, AI infrastructure"
ABOUT = "Slack, mail, wiki, drive, tickets and sales calls of an invented company, from the open benchmark EnterpriseRAG-Bench."
FILE = Path(__file__).parent / "redwood.json"  # not in static/: that folder is open to everyone, and locked questions are in here
# the big set is told apart by its document ids, never by a container name that somebody could choose
DOCS = ("dsid_%",)


def questions() -> list[dict]:
    return json.loads(FILE.read_text("utf-8")) if FILE.exists() else []


def containers(store) -> dict[str, str]:
    """Each container with its audience."""
    return {r["container_id"]: audience_of(r["container_id"]) for r in store.rows("SELECT DISTINCT container_id FROM chunks WHERE doc_id LIKE %s", DOCS)}


def counts(store) -> dict[str, int]:
    out = dict.fromkeys(AUDIENCES, 0)
    for r in store.rows("SELECT container_id, count(DISTINCT doc_id) AS n FROM chunks WHERE doc_id LIKE %s GROUP BY 1", DOCS):
        out[audience_of(r["container_id"])] += r["n"]
    return out


def name_of(doc_id: str, container: str, head: str) -> str:
    """A title people can read. In Slack the first line is only the channel, so the first message is added."""
    lines = [x.strip(" #*") for x in head.splitlines() if x.strip()]
    if not doc_id.startswith("dsid_") or not lines:
        return doc_id
    return (f"#{lines[0]}: {lines[1]}" if container.startswith("slack:") and len(lines) > 1 else lines[0])[:100]


def sync(store, permissions, people: dict[str, tuple[str, ...]]) -> None:
    """Give the demo personas the containers of their audiences, and take back what no longer fits."""
    all_of = containers(store)
    for person, audiences in people.items():
        has, may = set(permissions.containers(person)), {c for c, a in all_of.items() if a in audiences}
        for c in may - has:
            permissions.grant(person, c, None)
        for c in (has & set(all_of)) - may:
            permissions.revoke(person, c)


def documents(store, doc_ids: list[str], only: list[str]) -> list[dict]:
    """Name and first words of some documents, from the given containers only."""
    rows = store.rows("SELECT doc_id, container_id, left(text, 420) AS text FROM chunks WHERE chunk_id = ANY(%s) AND container_id = ANY(%s)",
                      ([f"{d}#0" for d in doc_ids], only))
    found = {r["doc_id"]: {"doc_id": r["doc_id"], "audience": audience_of(r["container_id"]), "name": name_of(r["doc_id"], r["container_id"], r["text"]),
                           "text": " ".join(" ".join(r["text"].splitlines()[1:]).split())} for r in rows}
    return [found[d] for d in dict.fromkeys(doc_ids) if d in found]
