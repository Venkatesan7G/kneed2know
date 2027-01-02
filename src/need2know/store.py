"""Chunks and the audit log in PostgreSQL. It never decides who may see anything."""
import hashlib
import json
import os
from contextlib import contextmanager
from datetime import UTC, datetime

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

SCHEMA = """
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS chunks (
  chunk_id text PRIMARY KEY, doc_id text NOT NULL, container_id text NOT NULL,
  label text NOT NULL DEFAULT 'restricted', source_type text NOT NULL, created_at timestamptz NOT NULL,
  text text NOT NULL, embedding vector(384) NOT NULL,
  tsv tsvector GENERATED ALWAYS AS (to_tsvector('english', text)) STORED);
CREATE INDEX IF NOT EXISTS chunks_container ON chunks (container_id);
CREATE INDEX IF NOT EXISTS chunks_doc ON chunks (doc_id);
CREATE INDEX IF NOT EXISTS chunks_words ON chunks USING gin (tsv);
CREATE TABLE IF NOT EXISTS audit_log (
  n bigserial PRIMARY KEY, request_id text NOT NULL, person text NOT NULL, agent text NOT NULL,
  chunk_ids jsonb NOT NULL, label text NOT NULL, model_version text NOT NULL, created_at text NOT NULL,
  prev_hash text NOT NULL, hash text NOT NULL);
ALTER TABLE audit_log ADD COLUMN IF NOT EXISTS refused text NOT NULL DEFAULT '';
CREATE TABLE IF NOT EXISTS traces (n bigserial PRIMARY KEY, at timestamptz NOT NULL DEFAULT now(), data jsonb NOT NULL);
CREATE INDEX IF NOT EXISTS traces_at ON traces (at);
CREATE TABLE IF NOT EXISTS settings (key text PRIMARY KEY, value jsonb NOT NULL);
CREATE TABLE IF NOT EXISTS extra_access (person text NOT NULL, source text NOT NULL, PRIMARY KEY (person, source));
CREATE TABLE IF NOT EXISTS attempts (n bigserial PRIMARY KEY, at timestamptz NOT NULL DEFAULT now(), person text NOT NULL,
  agent text NOT NULL, question text NOT NULL, documents jsonb NOT NULL, reviewed_by text);
CREATE TABLE IF NOT EXISTS sources (name text PRIMARY KEY, container text NOT NULL, audience text NOT NULL,
  label text NOT NULL);
ALTER TABLE audit_log ADD COLUMN IF NOT EXISTS action text NOT NULL DEFAULT '';
CREATE TABLE IF NOT EXISTS reads (person text NOT NULL, agent text NOT NULL, container_id text NOT NULL, label text NOT NULL,
  PRIMARY KEY (person, agent, container_id, label));
CREATE TABLE IF NOT EXISTS addresses (address text PRIMARY KEY, person text, preapproved boolean NOT NULL);
CREATE TABLE IF NOT EXISTS actions (id text PRIMARY KEY, person text NOT NULL, agent text NOT NULL, recipients jsonb NOT NULL,
  subject text NOT NULL, body text NOT NULL, containers jsonb NOT NULL, status text NOT NULL, at_once boolean NOT NULL,
  in_inbox boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS actions_person ON actions (person, created_at);
INSERT INTO sources VALUES ('demo-everyone', 'demo:everyone', 'everyone', 'internal'),
  ('demo-sales', 'demo:sales', 'sales', 'internal'),
  ('demo-privileged', 'demo:privileged', 'privileged', 'restricted') ON CONFLICT DO NOTHING;
"""
FIELDS = "chunk_id, doc_id, container_id, label, text"
HASHED = ("request_id", "person", "agent", "chunk_ids", "label", "model_version", "created_at", "prev_hash")
# The container filter is inside both halves of the search, so nothing else is ever ranked.
# Words count by how rare they are among the texts this person may read: "PM-197" matters, "ticket" hardly does.
# Without that, 9 of 24 clearly put questions did not have their text among the first 50.
# shortcut: exact vector scan, no ANN index; add HNSW with iterative scan past ~100k chunks.
# IS TRUE keeps the word index out of it: that finds locked texts first and drops them after, and the time taken shows how many.
# || '' unpacks a long text once and not again for every word
SEARCH = f"""
WITH v AS (SELECT chunk_id, row_number() OVER (ORDER BY embedding <=> %(vec)s::vector, chunk_id) AS r FROM chunks
      WHERE container_id = ANY(%(containers)s) ORDER BY r LIMIT 100),
w AS (SELECT quote_literal(l)::tsquery AS q FROM unnest(tsvector_to_array(to_tsvector('english', %(query)s))) l),
a AS MATERIALIZED (SELECT chunk_id, tsv || '' AS tsv FROM chunks WHERE container_id = ANY(%(containers)s)
      AND (tsv @@ (SELECT string_agg(q::text, ' | ')::tsquery FROM w)) IS TRUE),
h AS MATERIALIZED (SELECT w.q, chunk_id, ts_rank(tsv, w.q, 1) AS r FROM w JOIN a ON tsv @@ w.q),
d AS MATERIALIZED (SELECT q, ln(1 + (SELECT count(*) FROM chunks WHERE container_id = ANY(%(containers)s)) / count(*)::float) AS rare
      FROM h GROUP BY q),
t AS (SELECT chunk_id, row_number() OVER (ORDER BY sum(rare * h.r) DESC, chunk_id) AS r
      FROM h JOIN d USING (q) GROUP BY chunk_id ORDER BY r LIMIT 100),
f AS (SELECT chunk_id, sum(1.0 / (60 + r)) AS score FROM (SELECT * FROM v UNION ALL SELECT * FROM t) u
      GROUP BY chunk_id)
SELECT {', '.join('c.' + x for x in FIELDS.split(', '))}, CASE WHEN h1.chunk_id <> c.chunk_id THEN left(h1.text, 160) END AS title
FROM f JOIN chunks c USING (chunk_id)
LEFT JOIN chunks h1 ON h1.chunk_id = regexp_replace(c.chunk_id, '#[^#]*$', '#0') AND h1.doc_id = c.doc_id
  AND h1.container_id = c.container_id AND h1.label = c.label
ORDER BY score DESC, c.chunk_id LIMIT %(limit)s
"""


# Whole documents, with the same title and the same filter as the search.
PIECES = f"""SELECT {', '.join('c.' + x for x in FIELDS.split(', '))}, CASE WHEN h1.chunk_id <> c.chunk_id THEN left(h1.text, 160) END AS title
FROM chunks c LEFT JOIN chunks h1 ON h1.chunk_id = regexp_replace(c.chunk_id, '#[^#]*$', '#0') AND h1.doc_id = c.doc_id
  AND h1.container_id = c.container_id AND h1.label = c.label
WHERE c.container_id = ANY(%s) AND c.doc_id = ANY(%s) ORDER BY c.chunk_id LIMIT 60"""


def digest(record: dict) -> str:
    values: list[object] = [record[k] for k in HASHED]
    if record.get("refused"):  # added only when set, so rows written before the column keep their hash
        values.append(record["refused"])
    if record.get("action"):  # likewise; an object, so it cannot pass for a refusal
        values.append({"action": record["action"]})
    return hashlib.sha256(json.dumps(values).encode()).hexdigest()


def anchored(path: str) -> set[str]:
    """Hashes noted outside the database. A line still being written is skipped."""
    if not path or not os.path.exists(path):
        return set()
    with open(path) as fh:
        return {line.strip() for line in fh if line.endswith("\n")}


class Store:
    def __init__(self, url: str, anchor: str = ""):
        # opened by the first use; checked before each use, so a database restart is not noticed by anyone
        self.pool = ConnectionPool(url, min_size=1, max_size=16, timeout=5, reconnect_timeout=5, open=False, check=self._check,
                                   kwargs={"row_factory": dict_row, "connect_timeout": 5})
        self.anchor = anchor  # append-only file outside the database, so cut-off rows are noticed

    def _check(self, db) -> None:
        try:
            ConnectionPool.check_connection(db)
        except psycopg.Error:
            self.pool.drain()  # one dead connection means the others are dead too; trying each one takes seconds
            raise

    def connect(self):
        self.pool.open()  # does nothing if it is open
        return self.pool.connection()

    def setup(self) -> None:
        with self.connect() as db:
            db.execute("SELECT pg_advisory_xact_lock(1)")  # two instances may start at once
            db.execute(SCHEMA)

    @contextmanager
    def alone(self):
        """One gateway at a time sets up the permission service: two stores there would mean a right taken away in only one."""
        with self.connect() as db:
            db.execute("SELECT pg_advisory_xact_lock(4)")
            yield

    def rows(self, sql: str, params: tuple = ()) -> list[dict]:
        with self.connect() as db:
            return db.execute(sql, params).fetchall()

    def run(self, sql: str, params: tuple = ()) -> None:
        with self.connect() as db:
            db.execute(sql, params)

    def setting(self, key: str):
        found = self.rows("SELECT value FROM settings WHERE key = %s", (key,))
        return found[0]["value"] if found else None

    def set_setting(self, key: str, value) -> None:
        self.run("INSERT INTO settings VALUES (%s, %s) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                 (key, Jsonb(value)))

    def note_attempt(self, person: str, agent: str, question: str, documents: list[dict]) -> None:
        """Someone asked about something they may not read. Kept 90 days, for admins only."""
        self.run("DELETE FROM attempts WHERE at < now() - interval '90 days'")
        self.run("INSERT INTO attempts (person, agent, question, documents) VALUES (%s, %s, %s, %s)",
                 (person, agent, question, Jsonb(documents)))

    def recent(self, person: str, agent: str, limit: int = 12) -> list[dict]:
        """What this person asked lately through this app, newest first."""
        return [r["data"] for r in self.rows("SELECT data - 'flame' AS data FROM traces WHERE at > now() - interval '30 minutes' AND data->>'person' = %s"
                                             " AND data->>'agent' = %s ORDER BY n DESC LIMIT %s", (person, agent, limit))]

    def note_reads(self, person: str, agent: str, chunks: list[dict]) -> None:
        """Which containers this agent has text from, for good. Called before the text is handed over: no note, no text."""
        # shortcut: never forgotten, so an agent that read much can mail few people; let the person reset it when that hinders
        seen = {(c["container_id"], c["label"]) for c in chunks if c["label"] != "public"}
        if seen:
            with self.connect() as db:
                db.cursor().executemany("INSERT INTO reads VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING",
                                        [(person, agent, *x) for x in sorted(seen)])

    def reads(self, person: str, agent: str) -> list[dict]:
        """Everything but public text that this agent has got for this person."""
        return self.rows("SELECT container_id, label FROM reads WHERE person = %s AND agent = %s", (person, agent))

    def save_trace(self, data: dict) -> None:
        self.run("INSERT INTO traces (data) VALUES (%s)", (Jsonb(data),))

    def add(self, chunk: dict) -> None:
        with self.connect() as db:
            self._add(db, chunk)

    def replace(self, container: str, doc_id: str, chunks: list[dict]) -> None:
        """A new version of a document, all of it or nothing."""
        with self.connect() as db:
            db.execute("DELETE FROM chunks WHERE container_id = %s AND doc_id = %s", (container, doc_id))
            for chunk in chunks:
                self._add(db, chunk)

    def swap_samples(self, containers: list[str], chunks: list[dict], name: str) -> None:
        """Another sample company, all of it or nothing: stopped halfway, the demo had documents of none."""
        with self.connect() as db:
            db.execute("DELETE FROM chunks WHERE source_type = 'demo' AND container_id = ANY(%s)", (containers,))
            for chunk in chunks:
                self._add(db, chunk)
            db.execute("INSERT INTO settings VALUES ('demo_set', %s) ON CONFLICT (key) DO UPDATE SET value = excluded.value", (Jsonb(name),))

    @staticmethod
    def _add(db, chunk: dict) -> None:
        db.execute(
                "INSERT INTO chunks (chunk_id, doc_id, container_id, label, source_type, created_at, text, embedding)"
                " VALUES (%(chunk_id)s, %(doc_id)s, %(container_id)s, %(label)s, %(source_type)s, %(created_at)s,"
                " %(text)s, %(embedding)s::vector) ON CONFLICT (chunk_id) DO UPDATE SET doc_id = excluded.doc_id,"
                " container_id = excluded.container_id, label = excluded.label, source_type = excluded.source_type,"
                " created_at = excluded.created_at, text = excluded.text, embedding = excluded.embedding", chunk)

    def search(self, query: str, vector: str, containers: list[str], limit: int) -> list[dict]:
        with self.connect() as db:
            return db.execute(SEARCH, {"query": query, "vec": vector, "containers": containers,
                                       "limit": limit}, prepare=False).fetchall()  # a plan made for any person is slow for each

    def pieces(self, doc_ids: list[str], containers: list[str]) -> list[dict]:
        """All of some documents, as far as these containers go."""
        return self.rows(PIECES, (containers, doc_ids))

    def get(self, chunk_id: str, containers: list[str]) -> dict | None:
        with self.connect() as db:
            return db.execute(f"SELECT {FIELDS} FROM chunks WHERE chunk_id = %s AND container_id = ANY(%s)",
                              (chunk_id, containers)).fetchone()

    def readable(self, chunk_ids: list[str], containers: list[str]) -> set[str]:
        return {r["chunk_id"] for r in self.rows("SELECT chunk_id FROM chunks WHERE chunk_id = ANY(%s) AND container_id = ANY(%s)", (chunk_ids, containers))}

    def record(self, request_id: str, person: str, agent: str, chunks: list[dict], model: str,
               refused: str = "", action: str = "") -> None:
        labels = {c["label"] for c in chunks}
        with self.connect() as db:
            db.execute("SELECT pg_advisory_xact_lock(2)")  # one writer, or the chain forks
            last = db.execute("SELECT hash FROM audit_log ORDER BY n DESC LIMIT 1").fetchone()
            row: dict = {"request_id": request_id, "person": person, "agent": agent,
                   "chunk_ids": [c["chunk_id"] for c in chunks], "label": ",".join(sorted(labels)),
                   "model_version": model, "created_at": datetime.now(UTC).isoformat(),
                   "prev_hash": last["hash"] if last else "", "refused": refused, "action": action}
            row["hash"] = digest(row)
            db.execute(f"INSERT INTO audit_log ({', '.join(row)}) VALUES ({', '.join('%s' for _ in row)})",
                       [Jsonb(v) if k == "chunk_ids" else v for k, v in row.items()])
        if self.anchor:  # after the commit, so the file never names a row that was rolled back
            with open(self.anchor, "a") as fh:
                fh.write(row["hash"] + "\n")

    def audit_intact(self) -> bool:
        # shortcut: without an anchor file, or if it is deleted too, rows cut off the end go unnoticed.
        missing = anchored(self.anchor)  # read before the rows, so a row added meanwhile is no false alarm
        prev = ""
        with self.connect() as db:
            for row in db.execute("SELECT * FROM audit_log ORDER BY n"):
                if row["prev_hash"] != prev or digest(row) != row["hash"]:
                    return False
                prev = row["hash"]
                missing.discard(prev)
        return not missing
