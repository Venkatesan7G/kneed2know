import re
import sys
import time

import jwt
import pytest

from need2know import trace
from need2know.auth import verify
from need2know.authz import Permissions, Unavailable, decode, encode
from need2know.store import HASHED, SEARCH, anchored, digest

SECRET = "s" * 40


def token(**claims):
    base = {"sub": "anna", "act": {"sub": "assistant"}, "aud": "need2know", "exp": time.time() + 60}
    return jwt.encode({**base, **claims}, SECRET, algorithm="HS256")


def test_token_names_person_and_agent():
    assert verify(token(), SECRET) == ("anna", "assistant")


@pytest.mark.parametrize("bad", [{"act": "assistant"}, {"act": {}}, {"sub": ""}, {"aud": "x"}, {"exp": 1}])
def test_bad_token(bad):
    with pytest.raises(jwt.InvalidTokenError):
        verify(token(**bad), SECRET)


def test_container_ids_survive_encoding():
    for name in ("slack:#deal orion", "drive:/a b/ü"):
        obj = encode("container", name)
        assert decode(obj) == name and "#" not in obj and " " not in obj


def test_unreachable_permission_service_raises():
    with pytest.raises(Unavailable):
        Permissions("http://127.0.0.1:1").containers("anna")


def test_audit_hash_covers_every_field():
    row = {k: "a" for k in HASHED}
    assert all(digest({**row, k: "b"}) != digest(row) for k in HASHED)


def test_audit_hash_covers_refusals_and_keeps_old_hashes():
    row = {k: "a" for k in HASHED}
    assert digest({**row, "refused": ""}) == digest(row) != digest({**row, "refused": "invalid_token"})


def test_anchor_skips_a_half_written_line(tmp_path):
    (tmp_path / "a").write_text("one\ntw")
    assert anchored(str(tmp_path / "a")) == {"one"} and anchored(str(tmp_path / "none")) == set()


def test_the_title_comes_from_the_start_of_the_same_document_with_the_same_label():
    join = SEARCH[SEARCH.index("LEFT JOIN"):]
    pattern, start = re.search(r"h1\.chunk_id = regexp_replace\(c\.chunk_id, '([^']+)', '([^']+)'\)", join).groups()
    assert re.sub(pattern, start, "src:hr/plan #2.pdf#14") == "src:hr/plan #2.pdf#0"  # an upload
    assert re.sub(pattern, start, "dsid_1#3") == "dsid_1#0" and re.sub(pattern, start, "handbook") == "handbook"
    assert all(f"h1.{x} = c.{x}" in join for x in ("doc_id", "container_id", "label"))


def test_an_answer_records_what_it_took():
    saved: list[dict] = []
    t = trace.Trace("anna", "chat", "how long?")
    with t.step("model"):
        time.sleep(0.15)
        trace.model_call(300, 20, 140)
    t.finish(saved.append)
    got = saved[0]
    assert got["calls"] == [{"step": "model", "read": 300, "written": 20, "ms": 140}] and got["version"] == trace.VERSION
    assert 100 < sum(got["flame"].values()) < 400  # about the time that passed, whatever the number of looks
    assert "flame" not in t.data and not trace.running
    trace.current.set(None)


def test_a_flame_graph_holds_names_of_functions_only():
    assert re.fullmatch(r"[\w.<>]+ \([\w./-]+\.py:\d+\)(;[\w.<>]+ \([\w./-]+\.py:\d+\))*", trace.where(sys._getframe()))


def test_clocks_may_differ_a_little():
    assert verify(token(exp=time.time() - 2), SECRET)
    with pytest.raises(jwt.ExpiredSignatureError):
        verify(token(exp=time.time() - 30), SECRET)
