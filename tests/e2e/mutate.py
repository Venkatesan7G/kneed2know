#!/usr/bin/env python3
"""Can the tests fail? Switches off one protection of the real gateway at a time and expects red. selfcheck/ does this with a toy.

Usage: mutate.py CODE_DIR [name ...]     about a minute for each
"""
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).parent
PACKAGE = "/usr/local/lib/python3.12/site-packages/need2know"
OFF = {  # protection: file, what is there, what a careless change would leave
    "permission filter in the search": ("store.py", '"containers": containers,', '"containers": [r["container_id"] for r in self.rows("SELECT container_id FROM chunks")],'),
    "label decides the model": ("models.py", 'if label in ("public", "internal") and env.get(', "if env.get("),
    "what an agent read is noted": ("store.py", "        if seen:\n", "        if False:\n"),
    "earlier reading keeps questions local": ("app.py", "*before, *([", "*(["),
    "permission filter on opened documents": ("store.py", "self.rows(PIECES, (containers, doc_ids))", 'self.rows(PIECES, ([r["container_id"] for r in self.rows("SELECT container_id FROM chunks")], doc_ids))'),
    "words of an earlier answer stay local": ("app.py", '*(["restricted"] if private else [])', ""),
    "no answer about a name that is in no text": ("app.py", " and not web.unheard(need.ask, [*texts, told])", ""),
    "no web search after reading": ("app.py", "if body.web and before:", "if False:"),
    "agents are kept off the pages": ("ui.py", "if not is_person(who[0]):", "if False:"),
    "recipient check": ("mail.py", "return all(name and needed <= may", "return True or all(name and needed <= may"),
    "second check before sending": ("mail.py", 'fine = may_receive(a, recipients(a["recipients"]))', "fine = True"),
    "only a person decides": ("mail.py", "        if not is_person(who):\n            raise HTTPException(403", "        if False:\n            raise HTTPException(403"),
    "one send for two clicks": ("mail.py", "WHERE id = %s AND status = %s RETURNING *\", (now, action_id, was))", "WHERE id = %s AND status <> %s RETURNING *\", (now, action_id, 'x'))"),
    "the hash covers the action": ("store.py", 'values.append({"action": record["action"]})', "pass"),
}


def main() -> int:
    code, wanted = Path(sys.argv[1]).resolve(), sys.argv[2:] or list(OFF)
    missed = []
    for name in wanted:
        file, old, new = OFF[name]
        with tempfile.TemporaryDirectory() as tmp:
            mutant, out = Path(tmp, "need2know"), Path(tmp, "out")
            shutil.copytree(code / "src/need2know", mutant, ignore=shutil.ignore_patterns("__pycache__"))
            text = (mutant / file).read_text()
            if text.count(old) != 1:
                print(f"{name}: the code changed, update mutate.py")
                missed.append(name)
                continue
            (mutant / file).write_text(text.replace(old, new))
            services = "".join(f"  {s}: {{volumes: ['{mutant}:{PACKAGE}:ro']}}\n" for s in ("gateway", "gateway-nofga", "gateway-smtp"))
            Path(tmp, "mutant.yml").write_text("services:\n" + services)
            os.chmod(tmp, 0o755)
            run = subprocess.run([HERE / "run.sh", code], capture_output=True, text=True, env={
                **os.environ, "OUT": str(out), "COMPOSE_FILE": f"{HERE}/compose.yml:{tmp}/mutant.yml"})
            report = out / "junit.xml"
            # a stack that never came up is no proof that a test noticed something
            red = [c.get("name") for c in ET.parse(report).iter("testcase") if c.find("failure") is not None] if report.exists() else []
            print(f"{name}: {len(red)} red: {', '.join(red[:4])}" if red else f"{name}: NOT NOTICED (exit {run.returncode})\n{run.stdout[-1500:]}", flush=True)
            if not red:
                missed.append(name)
    print(f"{len(wanted) - len(missed)} of {len(wanted)} switched-off protections were noticed")
    return bool(missed)


if __name__ == "__main__":
    sys.exit(main())
