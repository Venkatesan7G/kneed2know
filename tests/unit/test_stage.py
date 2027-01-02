"""The demo page turns the recorded steps into scenes. Runs its real script in Node.js."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).parents[2] / "src/need2know/static"
RUN = """
const fs = require("fs"), [dir, steps, facts] = process.argv.slice(1);
const count = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`, REFUSED = /^This is not available/, standIn = false;
const code = fs.readFileSync(dir + "/stage.js", "utf8").replace('"use strict";', "").split("const Stage =")[0];
const how = fs.readFileSync(dir + "/app.js", "utf8").match(/function howFound[^]*?\\n}\\n/)[0];
eval(code + how + "console.log(JSON.stringify([makeBeats(JSON.parse(steps), JSON.parse(facts)), howFound(JSON.parse(steps))]))");
"""


def search(*ids, **more):
    return {"step": "search", "ms": 5, "left_out": 10, "chunks": [{"id": i, "label": "internal"} for i in ids], **more}


def model(step="model", where="local"):
    return {"step": step, "ms": 5, "where": where, "label": "restricted"}


def scenes(steps, answer="It is 5.", **more):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is not installed")
    facts = {"question": "q", "answer": answer, "person": "Employee", **more}
    out = subprocess.run([node, "-e", RUN, str(STATIC), json.dumps(steps), json.dumps(facts)], capture_output=True, text=True, encoding="utf-8", check=True)
    return json.loads(out.stdout)


START = [{"step": "permissions", "names": ["demo:everyone"]}, {"step": "understand", "question": "q", "parts": 1}]


def test_a_second_look_is_its_own_scene_and_the_lock_is_shown_once():
    beats, how = scenes([*START, search("a"), model("route"), model(), search(again="other words"), {"step": "audit"}], "This is not available with your access.")
    assert [b["name"] for b in beats] == ["Access", "Understand", "Find", "Pick", "Decide", "Read", "Look again", "Locked", "Refuse"]
    assert beats[6]["picked"] == ["a"]  # what the first look found stays on the desk
    assert "11 texts" in beats[2]["say"] and "second time" in how


def test_two_questions_answered_side_by_side_are_one_trip_each():
    mixed = [search("a"), search("b"), model("route"), model(), model("route"), model()]
    beats, how = scenes([*START[:1], {**START[1], "parts": 2}, *mixed, {"step": "audit"}])
    assert [b["name"] for b in beats] == ["Access", "Understand", "Find", "Pick", "Decide", "Answer", "Reply"]
    assert beats[2]["picked"] == ["a", "b"] and "2 questions" in beats[1]["say"] and "2 questions" in how
    assert "second" not in how


def test_the_shelves_of_a_big_company_are_shown_open():
    beats, _ = scenes([{"step": "permissions", "names": ["slack:#support", "gmail:group-1"]}], shelves=["everyone", "sales"])
    assert beats[0]["open"] == ["everyone", "sales"]
    assert scenes([{"step": "permissions", "names": []}], shelves=["everyone"])[0][0]["open"] == []
