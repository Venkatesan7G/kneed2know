"""Retrieval numbers on EnterpriseRAG-Bench, through the running gateway.

  python -m need2know.evaluate DATA_DIR      (needs GATEWAY_URL, TOKEN_SECRET; load the adapter first)
"""
import json
import os
import sys
import time
from pathlib import Path

import httpx
import jwt

from need2know.adapters.enterprise_rag import PEOPLE, person, visible


def token(who: str) -> dict:
    claims = {"sub": who, "act": {"sub": "eval"}, "aud": "need2know", "exp": int(time.time()) + 900}
    return {"Authorization": f"Bearer {jwt.encode(claims, os.environ['TOKEN_SECRET'], algorithm='HS256')}"}


def asker(http: httpx.Client, who: str, query: str) -> list[dict]:
    r = http.post("/v1/search", json={"query": query, "limit": 50}, headers=token(who))
    r.raise_for_status()
    return r.json()["chunks"]


def top_docs(chunks: list[dict], k: int = 10) -> list[str]:
    return list(dict.fromkeys(c["doc_id"] for c in chunks))[:k]


def recall(expected: set[str], found: list[str]) -> float:
    return len(expected & set(found)) / len(expected)


def main() -> None:
    data = Path(sys.argv[1])
    loaded = json.loads((data / "loaded.json").read_text())
    docs, containers = loaded["docs"], set(loaded["containers"])
    questions = [json.loads(line) for line in (data / "questions.jsonl").read_text("utf-8").splitlines()]
    http = httpx.Client(base_url=os.environ["GATEWAY_URL"], timeout=60)
    everything, own, returned, leaked, plain_docs, plain_forbidden, rows = [], [], 0, 0, 0, 0, []
    for n, q in enumerate(q for q in questions if set(q["expected_doc_ids"]) & set(docs)):
        expected = set(q["expected_doc_ids"]) & set(docs)
        full = top_docs(asker(http, "auditor", q["question"]))
        everything.append(recall(expected, full))
        i = n % PEOPLE
        allowed = visible(i, containers)
        got = asker(http, person(i), q["question"])
        returned += len(got)
        leaked += sum(c["container_id"] not in allowed for c in got)
        # what a search without the permission filter would have handed the model for this person
        plain_docs += len(full)
        plain_forbidden += sum(docs[d] not in allowed for d in full)
        mine = {d for d in expected if docs[d] in allowed}
        if mine:
            own.append(recall(mine, top_docs(got)))
        rows.append({"question_id": q["question_id"], "person": person(i), "auditor_recall": everything[-1]})
    result = {
        "documents": len(docs), "chunks": loaded["chunks"], "containers": len(containers),
        "questions": len(everything),
        "recall_at_10_reading_everything": round(sum(everything) / len(everything), 3),
        "questions_with_an_allowed_answer": len(own),
        "recall_at_10_for_employee_on_allowed_documents": round(sum(own) / len(own), 3),
        "chunks_returned_to_employees": returned,
        "chunks_returned_that_were_not_allowed": leaked,
        "unfiltered_search_share_of_forbidden_documents": round(plain_forbidden / plain_docs, 3),
    }
    (data / "retrieval.json").write_text(json.dumps({"summary": result, "questions": rows}, indent=1))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
