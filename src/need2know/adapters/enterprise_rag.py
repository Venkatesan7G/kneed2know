"""EnterpriseRAG-Bench -> gateway: documents become chunks, generated access becomes grants.

  python -m need2know.adapters.enterprise_rag DATA_DIR [--docs 6000 | --grants-only]
  ... DATA_DIR --docs 1200 --rotate SEED      random documents that DATA_DIR/loaded.json does not have
  ... DATA_DIR --docs 10000 --bulk            adds the documents of the demo company Redwood straight to DATABASE_URL, many at once

Downloads the benchmark into DATA_DIR, keeps every document a question expects plus random others,
and loads them through the admin API (GATEWAY_URL, ADMIN_TOKEN). The benchmark has no permission
data, so containers, teams and grants are GENERATED here (README section 11).
"""
import argparse
import hashlib
import json
import os
import random
import re
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

RELEASE = "https://github.com/onyx-dot-app/EnterpriseRAG-Bench/releases/latest/download"
API = "https://api.github.com/repos/onyx-dot-app/EnterpriseRAG-Bench/releases/latest"
TEAMS, PEOPLE, BUCKETS, PUBLIC_SHARE = 6, 40, 8, 10
NAME = re.compile(r"([a-z_]+)/(dsid_[0-9a-f]+)__.*\.txt$")


def stable(text: str) -> int:
    return int(hashlib.sha256(text.encode()).hexdigest(), 16)


def container_of(source: str, doc_id: str, text: str) -> str:
    if source == "slack":  # the first line is the channel
        return f"slack:#{text.split(chr(10), 1)[0].strip()[:80]}"
    return f"{source}:group-{stable(doc_id) % BUCKETS}"


def teams_of(container: str) -> list[int]:
    """Which teams see a container: about one in ten is company-wide, the rest belong to one team."""
    h = stable("team:" + container)
    return list(range(TEAMS)) if h % 100 < PUBLIC_SHARE else [(h // 100) % TEAMS]


# who reads what when the set is shown as the demo company Redwood; generated here like the rest of the permissions
OPEN = {"all-hands", "announcements", "random", "new-hires", "general", "docs", "product", "devex", "architecture", "design",
        "sports", "lunch-plans", "memes", "eng", "eng-platform", "eng-runtime", "eng-ml", "eng-infra", "eng-releases",
        "eng-oncall", "eng-sre"}
SELLING = {"sales", "customer-success", "partnerships", "support", "marketing"}


def audience_of(container: str) -> str:
    """Mailboxes, finance, staff matters, security and every channel not listed are for privileged people only."""
    source, _, name = container.partition(":")
    if source == "slack":
        name = name.removeprefix("#")
        return "everyone" if name in OPEN else "sales" if name in SELLING else "privileged"
    return {"hubspot": "sales", "fireflies": "sales", "confluence": "everyone", "github": "everyone", "google_drive": "everyone",
            "jira": "everyone", "linear": "everyone"}.get(source, "privileged")


def person(i: int) -> str:
    return f"emp-{i:02}"


def visible(i: int, containers: set[str]) -> set[str]:
    return {c for c in containers if i % TEAMS in teams_of(c)}


def split(text: str, size: int = 1500) -> list[str]:
    """Cut on line breaks into pieces of at most `size` characters."""
    pieces, buf = [], ""
    for line in text.splitlines(keepends=True):
        while line:
            if len(buf) + len(line) > size and buf:
                pieces.append(buf)
                buf = ""
            buf, line = buf + line[:size], line[size:]
    return [p for p in [*pieces, buf] if p.strip()]


def download(data: Path, name: str) -> Path:
    path = data / name
    if not path.exists():
        part = path.with_suffix(".part")
        urllib.request.urlretrieve(f"{RELEASE}/{name}", part)
        part.replace(path)
    return path


def select(data: Path, total: int, seed: int = 1, skip: frozenset[str] = frozenset()) -> list[dict]:
    """Every expected document plus a random sample of the rest. With `skip`: only random ones, none of those."""
    questions = [json.loads(line) for line in download(data, "questions.jsonl").read_text("utf-8").splitlines()]
    wanted = set() if skip else {d for q in questions for d in q["expected_doc_ids"]}
    with urllib.request.urlopen(API) as r:
        slices = sorted(a["name"] for a in json.load(r)["assets"]
                        if re.fullmatch(r"[a-z_]+_slice_\d+\.zip", a["name"]))
    gold: list[dict] = []
    others: list[dict] = []
    rng = random.Random(seed)
    per_slice = 2 * total // len(slices) + 1
    for name in slices:
        with zipfile.ZipFile(download(data, name)) as z:
            files = [(m, f) for f in z.namelist() if (m := NAME.search(f)) and m[2] not in skip]
            chosen = {f for m, f in files if m[2] in wanted}
            chosen |= {f for _, f in rng.sample(files, min(per_slice, len(files)))}
            for m, f in files:
                if f in chosen:
                    doc = {"doc_id": m[2], "source": m[1], "text": z.read(f).decode("utf-8", "replace")}
                    (gold if m[2] in wanted else others).append(doc)
        print(f"{name}: {len(gold)}/{len(wanted)} expected documents found", flush=True)
    return gold + rng.sample(others, max(0, min(total - len(gold), len(others))))


def chunks(doc: dict) -> list[dict]:
    container = container_of(doc["source"], doc["doc_id"], doc["text"])
    return [{"chunk_id": f"{doc['doc_id']}#{i}", "doc_id": doc["doc_id"], "container_id": container,
             "label": "internal", "source_type": doc["source"], "created_at": "2026-01-01T00:00:00Z", "text": text}
            for i, text in enumerate(split(doc["text"].replace("\x00", "")))]


def bulk(docs: list[dict]) -> None:
    """Embeds in batches and writes to the database directly. Privileged texts get the label restricted."""
    from need2know import embed
    from need2know.store import Store
    store = Store(os.environ["DATABASE_URL"])
    have = {r["chunk_id"] for r in store.rows("SELECT chunk_id FROM chunks WHERE chunk_id LIKE 'dsid_%%'")}
    rows = [c for d in docs for c in chunks(d) if c["chunk_id"] not in have]
    print(f"{len(have)} texts are there, {len(rows)} to add", flush=True)
    for at in range(0, len(rows), 512):
        part = rows[at:at + 512]
        with store.connect() as db:
            for c, vector in zip(part, embed.model().embed([c["text"] for c in part], batch_size=32)):
                c.update(embedding=embed.literal(vector), label="restricted" if audience_of(c["container_id"]) == "privileged" else "internal")
            db.cursor().executemany(
                "INSERT INTO chunks (chunk_id, doc_id, container_id, label, source_type, created_at, text, embedding) VALUES (%(chunk_id)s,"
                " %(doc_id)s, %(container_id)s, %(label)s, %(source_type)s, %(created_at)s, %(text)s, %(embedding)s::vector)"
                " ON CONFLICT DO NOTHING", part)
        print(f"  {min(at + 512, len(rows))}/{len(rows)}", flush=True)
    secret = [r["container_id"] for r in store.rows("SELECT DISTINCT container_id FROM chunks WHERE chunk_id LIKE 'dsid_%%'")
              if audience_of(r["container_id"]) == "privileged"]
    store.run("UPDATE chunks SET label = 'restricted' WHERE label = 'internal' AND container_id = ANY(%s)", (secret,))
    store.pool.close()


def main() -> None:
    args = argparse.ArgumentParser()
    args.add_argument("data", type=Path)
    args.add_argument("--docs", type=int, default=6000)
    args.add_argument("--grants-only", action="store_true", help="reload permissions, keep the loaded chunks")
    args.add_argument("--rotate", type=int, metavar="SEED", help="load different documents, into an empty gateway")
    args.add_argument("--bulk", action="store_true", help="add documents directly to DATABASE_URL, for the demo company")
    a = args.parse_args()
    a.data.mkdir(parents=True, exist_ok=True)
    if a.bulk:
        return bulk(select(a.data, a.docs))
    if a.grants_only:
        containers = set(json.loads((a.data / "loaded.json").read_text())["containers"])
    else:
        loaded = json.loads((a.data / "loaded.json").read_text())["docs"] if a.rotate else {}
        docs = select(a.data, a.docs, a.rotate or 1, frozenset(loaded))
        rows = [c for d in docs for c in chunks(d)]
        containers = {c["container_id"] for c in rows}
    http = httpx.Client(base_url=os.environ["GATEWAY_URL"], timeout=120,
                        headers={"Authorization": f"Bearer {os.environ['ADMIN_TOKEN']}"})

    def post(path: str, body: dict) -> None:
        http.post(path, json=body).raise_for_status()

    for i in range(PEOPLE):
        for c in sorted(visible(i, containers)):
            post("/admin/grants", {"person": person(i), "container_id": c})
    for c in containers:  # quality baseline: someone who may read everything
        post("/admin/grants", {"person": "auditor", "container_id": c})
    if a.grants_only:
        return
    print(f"loading {len(docs)} documents, {len(rows)} chunks, {len(containers)} containers", flush=True)
    with ThreadPoolExecutor(4) as pool:
        for n, _ in enumerate(pool.map(lambda c: post("/admin/chunks", c), rows), 1):
            if n % 2000 == 0:
                print(f"  {n}/{len(rows)}", flush=True)
    (a.data / (f"loaded-{a.rotate}.json" if a.rotate else "loaded.json")).write_text(json.dumps(
        {"docs": {d["doc_id"]: container_of(d["source"], d["doc_id"], d["text"]) for d in docs},
         "chunks": len(rows), "containers": sorted(containers)}))


if __name__ == "__main__":
    main()
