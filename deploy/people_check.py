"""Random questions about random documents in the database, asked the way people in different moods type.

Nothing is prepared: each run draws documents, lets the local model write a question whose answer is a literal piece
of the document, then lets it retype that question in a mood. For every failure it says which stage lost the answer.

  people_check.py --n 40 --seed 7 [--db need2know --url http://127.0.0.1:8600] --out FILE.jsonl
  people_check.py --replay FILE.jsonl --out NEW.jsonl      the same questions again, to compare before and after
A question must carry a name or identifier that few documents have, and so must the retyped one. Without that ("what is the
target date for the paperwork?") nobody could find the one right text among thousands, and the score means nothing.
Needs TOKEN_SECRET, the gateway, and the local model on MODEL_URL. Reads the database through docker.
"""
import argparse
import collections
import difflib
import json
import os
import re
import subprocess
import time
from pathlib import Path

import httpx

from need2know.evaluate import token

MOODS = {
    "calm": "calm and polite, a full sentence",
    "angry": "angry and fed up, has asked before and got nothing useful, some capital letters, blames the tool",
    "sad": "sad and exhausted, having a terrible day, mentions it before getting to the point",
    "rushing": "running to a meeting that starts in two minutes, very short, lower case, no punctuation, abbreviations",
    "typos": "typing with one thumb on a phone, four or more spelling mistakes, no capitals",
    "new here": "new in the company, unsure of the right terms, describes the topic in everyday words, but keeps names of people, customers and systems",
    "rambling": "rambling, two sentences of unrelated chatter around the real question",
    "second language": "not a native English speaker, simple words and small grammar mistakes",
    "keywords": "types only three to six search keywords, not a sentence",
}
MODEL_URL, MODEL = os.environ.get("MODEL_URL", "http://127.0.0.1:11500"), os.environ.get("EVAL_MODEL", "qwen3.5:4b")


CRASHES: list[str] = []
GATEWAY_ERRORS: list[str] = []


def chat(system: str, user: str, temperature: float = 0.0, schema: dict | None = None) -> str:
    body = {"model": MODEL, "stream": False, "think": False, "options": {"temperature": temperature},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    if schema:
        body["format"] = schema
    r = httpx.post(f"{MODEL_URL}/api/chat", json=body, timeout=120)
    if r.status_code >= 500:  # the model server restarts itself after a crash; count it, do not hide it
        CRASHES.append(r.text[:200])
        time.sleep(1)
        r = httpx.post(f"{MODEL_URL}/api/chat", json=body, timeout=120)
    return r.raise_for_status().json()["message"]["content"].strip()


def rows(db: str, sql: str) -> list[dict]:
    out = subprocess.run(["docker", "exec", "-i", "n2k-eval-db-1", "psql", "-U", "postgres", "-d", db, "-tA", "-c",
                          f"SELECT row_to_json(x) FROM ({sql}) x"], capture_output=True, text=True, check=True).stdout
    return [json.loads(line) for line in out.splitlines() if line]


def plain(text: str) -> str:
    return re.sub(r"[^\w]+", " ", text.lower()).strip()


def names(question: str, text: str) -> list[str]:
    """Words of the question that point to one thing: a name, a number or an identifier that is also in the text."""
    words = [w.strip(".,?!:;()'\"") for w in question.split()]
    marked = [w for i, w in enumerate(words) if len(w) > 2 and re.search(r"[A-Z]" if i else r"[A-Z].*[A-Z]", w) or re.search(r"\d|\w[-_./]\w", w)]
    return [w for w in marked if w.lower().removesuffix("'s") in text.lower()]


def rare(db: str, named: list[str]) -> list[str]:
    """Only names found in few documents. The company's own name, or "GPU", does not say which text is meant."""
    few = []
    for n in named:
        word = n.lower().removesuffix("'s").replace("'", "''")
        if rows(db, f"SELECT count(DISTINCT doc_id) AS n FROM chunks WHERE position('{word}' IN lower(text)) > 0")[0]["n"] <= 20:
            few.append(n)
    return few


def keeps(named: list[str], typed: str) -> bool:
    """Is one of the names still there? Spelling mistakes are fine, that is the point of the moods."""
    words = [w for w in re.split(r"[\s,?!]+", typed.lower()) if w]
    return any(difflib.get_close_matches(n.lower(), words, 1, 0.7) or n.lower() in typed.lower() for n in named)


FACT = {"type": "object", "required": ["question", "answer"],
        "properties": {"question": {"type": "string"}, "answer": {"type": "string"}}}


def make(chunk: dict) -> dict | None:
    """One question with a literal answer, or None if this text has no usable fact."""
    try:
        made = json.loads(chat(
            "You write test questions for a company search tool. From the text, pick one specific fact an employee might "
            "need. Write a question that names the customer, project, ticket, system or person it is about, so that it can be "
            "found among thousands of documents; never say 'the text', 'this document' or 'the meeting' without saying which. "
            "The answer must be copied word for word from the text, 1 to 8 words, and must not appear in the question.",
            chunk["text"][:1500], 0.4, FACT))
    except (ValueError, KeyError):
        return None
    q, a = made["question"].strip(), made["answer"].strip()
    if not 1 <= len(plain(a).split()) <= 10 or plain(a) not in plain(chunk["text"]) or plain(a) in plain(q) or len(q) < 20 or not names(q, chunk["text"]):
        return None
    return {"question": q, "answer": a}


def retype(question: str, mood: str, named: list[str]) -> str:
    for _ in range(3):
        typed = chat("Retype the question as a chat message from one person. Keep what they want to know and the names needed to "
                     f"find it. Do not answer it. The person is: {MOODS[mood]}. Reply with the message only.", question, 0.9)
        # the small model sometimes ends up asking for something else, which no answer could then get right
        if keeps(named, typed) and chat("Does the message ask for the same fact as the question, whatever its tone? Reply YES or NO.",
                                        f"Question: {question}\nMessage: {typed}").upper().startswith("YES"):
            return typed
    return ""


def right(question: str, answer: str, given: str) -> bool:
    if plain(answer) in plain(given):
        return True
    verdict = chat("Compare an answer with the known correct answer. Reply YES if it states the same fact, even in other "
                   "words or among other facts. Reply NO if it is different, missing or says it does not know.",
                   f"Question: {question}\nCorrect answer: {answer}\nGiven answer: {given[:1200]}")
    return verdict.upper().startswith("YES")


def main() -> None:
    args = argparse.ArgumentParser()
    args.add_argument("--n", type=int, default=40)
    args.add_argument("--seed", type=int, default=int(time.time()))
    args.add_argument("--db", default="need2know")
    args.add_argument("--url", default="http://127.0.0.1:8600")
    args.add_argument("--replay", help="ask the questions of an earlier run again")
    args.add_argument("--out", required=True)
    a = args.parse_args()
    http = httpx.Client(base_url=a.url, timeout=120)
    pool = rows(a.db, "SELECT chunk_id, doc_id, container_id, source_type, text FROM chunks WHERE source_type NOT IN"
                      f" ('demo','upload','check') AND length(text) > 400 ORDER BY md5(chunk_id || '{a.seed}') LIMIT {a.n * 12}")
    moods = list(MOODS)
    earlier = [json.loads(line) for line in Path(a.replay).read_text().splitlines()] if a.replay else []
    if earlier:
        a.n = len(earlier)
        pool = [{"chunk_id": r["chunk"], "doc_id": r["doc"], "source_type": r["source"], "again": r} for r in earlier]

    def ask(question: str) -> tuple[dict, dict]:
        try:
            r = http.post("/v1/answer", json={"question": question}, headers=token("auditor"))
            problem = f"{r.status_code} {r.text[:150]}" if r.status_code >= 500 else ""
        except httpx.TransportError as exc:
            problem = type(exc).__name__
        if problem:
            GATEWAY_ERRORS.append(problem)
            time.sleep(5)
            r = http.post("/v1/answer", json={"question": question}, headers=token("auditor"))
        out = r.raise_for_status().json()
        steps = rows(a.db, f"SELECT data FROM traces WHERE data->>'request_id' = '{out['request_id']}'")[0]["data"]["steps"]
        return out, {s["step"]: s for s in steps}

    def rank(question: str, doc: str) -> int | None:
        found = http.post("/v1/search", json={"query": question, "limit": 50}, headers=token("auditor")).raise_for_status()
        docs = list(dict.fromkeys(c["doc_id"] for c in found.json()["chunks"]))
        return docs.index(doc) + 1 if doc in docs else None

    skipped = 0
    done, stages, by_mood = 0, collections.Counter(), collections.defaultdict(lambda: [0, 0])
    clean_right = 0
    with open(a.out, "w") as fh:
        for chunk in pool:
            if done == a.n:
                break
            again = chunk.get("again")
            fact = {k: again[k] for k in ("question", "answer")} if again else make(chunk)
            named = rare(a.db, names(fact["question"], chunk["text"])) if fact and not again else []
            if not fact or not (named or again):
                skipped += 1
                continue
            mood = again["mood"] if again else moods[done % len(moods)]
            typed = again["typed"] if again else retype(fact["question"], mood, named)
            if not typed:
                skipped += 1
                continue
            row = {**fact, "doc": chunk["doc_id"], "chunk": chunk["chunk_id"], "source": chunk["source_type"], "mood": mood, "typed": typed}
            clean, _ = ask(fact["question"])
            row["clean_ok"] = right(fact["question"], fact["answer"], clean["answer"])
            start = time.time()
            out, steps = ask(typed)
            row.update(ms=round((time.time() - start) * 1000), given=out["answer"], understood=out.get("understood"),
                       ok=right(fact["question"], fact["answer"], out["answer"]), left_out=steps["search"].get("left_out"),
                       used=[s["doc_id"] for s in out["sources"]], rank_clean=rank(fact["question"], chunk["doc_id"]),
                       rank_typed=rank(typed, chunk["doc_id"]), rank_understood=rank(out.get("understood") or typed, chunk["doc_id"]))
            row["had_text"] = chunk["chunk_id"] in [s["chunk_id"] for s in out["sources"]]
            r = row["rank_understood"]
            row["stage"] = ("ok" if row["ok"] else "model: had the right text" if row["had_text"]
                            else "chunk: right document, wrong piece" if chunk["doc_id"] in row["used"]
                            else "search: not in the first 50" if r is None else "cut: found by search, then dropped")
            done += 1
            clean_right += row["clean_ok"]
            stages[row["stage"]] += 1
            by_mood[mood][0] += row["ok"]
            by_mood[mood][1] += 1
            fh.write(json.dumps(row) + "\n")
            fh.flush()
    print(f"seed {a.seed}, {done} questions ({skipped} texts gave no fair question): {clean_right} right when asked cleanly, {stages['ok']} right as typed")
    for name, n in stages.most_common():
        print(f"  {n:3}  {name}")
    print(f"  model errors in the test itself: {len(CRASHES)}, gateway errors: {GATEWAY_ERRORS}")
    print("  by mood:", ", ".join(f"{m} {x}/{n}" for m, (x, n) in by_mood.items()))


if __name__ == "__main__":
    main()
