"""How well does the app answer the benchmark's own questions on the loaded Redwood documents? Writes the demo's sample questions.

Asks every question that has exactly one expected document, as privileged. Right means: that document was used, and at least half
of the telling words and all numbers of the first expected fact are in the answer. This counts words, it is no human judgement.
Only right ones become sample questions, so the demo shows what works; the share printed here is the honest number.
  redwood_check.py QUESTIONS.jsonl [--n 370] [--write src/need2know/redwood.json]
Needs start.sh running, Redwood chosen in the demo, and DEMO_PASSWORD.
"""
import argparse
import collections
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor

import httpx

HERE = "http://localhost:8600"
SMALL = {"the", "a", "an", "and", "or", "of", "to", "in", "on", "at", "by", "for", "with", "from", "is", "are", "was", "were", "be", "been", "it", "its", "this", "that", "these", "those", "as", "not", "no", "than", "then", "when", "which", "who", "what", "how"}
args = argparse.ArgumentParser()
args.add_argument("questions")
args.add_argument("--n", type=int, default=1000)
args.add_argument("--write")
a = args.parse_args()


def words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+(?:[._-][a-z0-9]+)*", text.lower()) if w not in SMALL}


def ask(q: dict) -> dict:
    out = http.post("/ui/demo/ask", json={"persona": "privileged", "question": q["question"]})
    if out.status_code != 200:
        return {"q": q, "why": f"error {out.status_code}"}
    out = out.json()
    source = next((s for s in out["sources"] if s["doc_id"] == q["expected_doc_ids"][0]), None)
    want, got = words(q["answer_facts"][0]) - words(q["question"]), words(out["answer"])
    numbers = {w for w in want if w[0].isdigit()}
    why = ("document not used" if not source else "" if not want or (len(want & got) * 2 >= len(want) and numbers <= got) else "words missing")
    return {"q": q, "why": why, "source": source, "answer": out["answer"]}


token = httpx.post("http://localhost:8081/realms/need2know/protocol/openid-connect/token", data={
    "grant_type": "password", "client_id": "need2know-web", "username": "admin",
    "password": os.environ["DEMO_PASSWORD"]}).raise_for_status().json()["access_token"]
http = httpx.Client(base_url=HERE, timeout=300, headers={"Authorization": f"Bearer {token}"})
with open(a.questions, encoding="utf-8") as f:
    todo = [q for q in map(json.loads, f) if len(q["expected_doc_ids"]) == 1 and q["answer_facts"]][:a.n]
with ThreadPoolExecutor(3) as pool:
    results = list(pool.map(ask, todo))
print(len(results), "questions", dict(collections.Counter(r["why"] or "right" for r in results)))
print("right per kind", {k: f"{sum(not r['why'] for r in results if r['q']['question_type'] == k)}/{sum(r['q']['question_type'] == k for r in results)}"
                         for k in sorted({q["question_type"] for q in todo})})
for r in [r for r in results if r["why"]][:12]:
    print("-", r["why"], "|", r["q"]["question"][:140], "|", r.get("answer", "")[:160].replace("\n", " "))
if a.write:
    good = [{"audience": r["source"]["audience"], "question": r["q"]["question"], "doc_id": r["source"]["doc_id"], "name": r["source"]["name"]}
            for r in results if not r["why"] and r["source"].get("audience")]
    good.sort(key=lambda q: len(q["question"]))  # the short ones are the ones people see first
    for q in reversed(good):
        if q["audience"] == "privileged" and len(q["question"]) < 110:
            q["secret"] = True
            break
    with open(a.write, "w", encoding="utf-8") as f:
        json.dump(good, f, indent=1, ensure_ascii=False)
    print("written", dict(collections.Counter(q["audience"] for q in good)))
