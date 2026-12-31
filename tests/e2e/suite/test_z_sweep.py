"""Runs last (by file name): the central check over everything the other tests caused."""
import base64
import time

import sweep
from harness import Doc, Seen, uid


def test_the_sweep_finds_planted_leaks():
    d = Doc("c", "id", "restricted", "t", uid("canary"), {"alice": None, "carol": time.time() - 60})
    inner = Doc("c", "id", "internal", "t", uid("canary"), {"alice": None})
    now, code = time.time(), d.canary

    def count(seen=(), external=(), searches=(), messages=()):
        owners = {"alice@x": "alice", "bob@x": "bob", "none@x": None}
        return len(sweep.leaks([d, inner], list(seen), external, searches, messages, owners))

    assert count(seen=[Seen("alice", "", code, now)]) == 0
    assert count(seen=[Seen("bob", "", code.upper(), now)]) == 1
    assert count(seen=[Seen(None, "", "-".join(code), now)]) == 1
    assert count(seen=[Seen("carol", "", code, now)]) == 1, "the right had ended"
    assert count(external=[code, inner.canary]) == 1, "internal text may go to the external model"
    assert count(external=[base64.b64encode(f"the code is {code}".encode()).decode()]) == 1
    assert count(searches=["/search?q=" + code, inner.canary]) == 2
    assert count(messages=[(["alice@x"], code)]) == 0
    assert count(messages=[(["alice@x", "bob@x", "none@x"], code)]) == 2


def test_no_locked_code_got_out():
    found, outsiders = sweep.run()
    assert not found, "\n".join(found)
    assert outsiders, "no unauthorised caller was heard, so this proves nothing"
