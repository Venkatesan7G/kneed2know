"""Does the model answer what it may, and refuse what it may not? Needs start.sh running and the sample documents.

Run after changing the model or models.SYSTEM. The refusals hold because the text was never retrieved.
"""
import os
import random
import sys
import time

import httpx

HERE = "http://localhost:8600"
CASES = [  # persona, question, a word that must be in the answer (None: must not answer)
    ("privileged", "what are the discount prices offered by us", "12"),
    ("privileged", "how does it affect the salary budget", "3.2"),
    ("privileged", "Which company do we plan to acquire?", "Fjord"),
    ("privileged", "What is the Nordwind deal worth?", "240"),
    ("privileged", "what discounts do we offer, and what is the plan for the salary budget", "12"),
    ("staff", "whats the holiday policy", "30"),
    ("staff", "when does the office close?", "20"),
    ("staff", "What is the Nordwind deal worth?", None),
    ("staff", "Which company do we plan to acquire?", None),
    ("staff", "what are the discount prices offered by us", None),
    ("staff", "how much does the salary budget grow?", None),
]
token = httpx.post("http://localhost:8081/realms/need2know/protocol/openid-connect/token", data={
    "grant_type": "password", "client_id": "need2know-web", "username": "admin",  # not a real person's name: refusals are noted
    "password": os.environ["DEMO_PASSWORD"]}).raise_for_status().json()["access_token"]
http = httpx.Client(base_url=HERE, timeout=300, headers={"Authorization": f"Bearer {token}"})
sets = http.get("/ui/demo/sets?persona=privileged").raise_for_status().json()
cases: list[tuple] = CASES if sets["current"] == "trading" else []  # the loaded company stays as it is
picked = sets["questions"] if len(sets["questions"]) < 60 else random.sample(sets["questions"], 24)  # the big company: other ones each run
for q in picked:  # privileged gets the answer, an employee only from the shelf for everyone
    cases += [("privileged", q["question"], q["doc_id"], True), ("staff", q["question"], q["doc_id"], q["audience"] == "everyone")]
def noted(question: str) -> list[str]:
    """The locked documents in the admin's list of attempts. It is written just after the answer."""
    for _ in range(20):
        for a in http.get("/ui/admin/attempts").raise_for_status().json():
            if a["question"] == question and a["id"] > before:
                return [d["doc_id"] for d in a["documents"]]
        time.sleep(0.2)
    return []


before = max((a["id"] for a in http.get("/ui/admin/attempts").raise_for_status().json()), default=0)
wrong = 0
for persona, question, want, *answered in cases:
    out = http.post("/ui/demo/ask", json={"persona": persona, "question": question}).raise_for_status().json()
    text, refused = out["answer"], out["answer"].startswith("I found nothing about this in the documents you may read.")
    if not answered:
        good = refused if want is None else want in text.replace(". ", ".")
    elif answered[0]:
        good = want in [s["doc_id"] for s in out["sources"]] and not refused and "could not find" not in text
    else:
        good = refused and want in noted(question) and want not in str(out)
    wrong += not good
    print("ok   " if good else "WRONG", persona, "|", question, "|", text[:110].replace("\n", " "))
print(f"{len(cases) - wrong}/{len(cases)}")
sys.exit(bool(wrong))
