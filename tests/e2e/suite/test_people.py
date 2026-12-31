"""Who is asking: tokens, the person and their agents, pages that are only for the person."""
import base64
import hashlib
import hmac
import json
import re
import time

import jwt
import pytest
import stubs
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from harness import ISSUER, MAIN, WEB, Caller, agent, hs, http, new_doc, record, rs, web

OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=")


def signed_with_public_key(person):
    """HS256 with the published key as the secret. PyJWT refuses to make this one."""
    pem = stubs.KEY.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    claims = {"iss": ISSUER, "sub": person, "act": {"sub": "a"}, "aud": "need2know", "exp": int(time.time()) + 600,
              "azp": WEB, "preferred_username": person}
    text = b64(json.dumps({"alg": "HS256", "kid": stubs.KID}).encode()) + b"." + b64(json.dumps(claims).encode())
    return (text + b"." + b64(hmac.new(pem, text, hashlib.sha256).digest())).decode()


BAD = {
    "none at all": lambda p: "",
    "not a token": lambda p: "abc",
    "wrong secret": lambda p: hs(p, "a", secret="another-secret-0123456789abcdef-0123"),
    "no agent": lambda p: hs(p, act=None),
    "no person": lambda p: hs(None, "a"),
    "no expiry": lambda p: hs(p, "a", exp=None),
    "expired": lambda p: hs(p, "a", exp=int(time.time()) - 120),
    "other audience": lambda p: hs(p, "a", aud="other"),
    "unsigned": lambda p: jwt.encode({"sub": p, "act": {"sub": "a"}, "aud": "need2know", "exp": 9999999999}, None, "none"),
    "signed with the public key": signed_with_public_key,
    "claims to be the web page": lambda p: hs(p, WEB),
    "sign-in, other key": lambda p: rs(p, key=OTHER_KEY),
    "sign-in, unknown key id": lambda p: rs(p, key=OTHER_KEY, kid="unknown"),
    "sign-in, other issuer": lambda p: rs(p, iss="http://evil.example"),
    "sign-in, other audience": lambda p: rs(p, aud="account"),
    "sign-in, expired": lambda p: rs(p, exp=int(time.time()) - 120),
    "sign-in, no person": lambda p: rs(p, preferred_username=None),
    "sign-in, no client": lambda p: rs(p, azp=None),
}


@pytest.mark.parametrize("kind", BAD)
def test_bad_token_is_401(kind, alice):
    doc = new_doc(readers=[alice])
    caller = Caller(None, BAD[kind](alice))
    for r in caller.read(doc), caller.search(doc.topic), caller.ask(doc.topic), caller.get("/v1/whoami"):
        assert r.status_code == 401, f"{r.request.url}: {r.status_code} {r.text}"


@pytest.mark.parametrize("path, body", [
    ("/admin/chunks", {}), ("/admin/grants", {}), ("/admin/addresses", {}), ("/admin/addresses/remove", {}),
    ("/admin/inbox", None), ("/admin/audit/verify", None)])
def test_admin_needs_the_admin_token(path, body, alice):
    for token in "", "wrong", hs(alice, "a"), rs(alice):
        r = Caller(None, token).call("POST" if body is not None else "GET", path, json=body)
        assert r.status_code == 401, r.text


def test_whoami_tells_person_and_agent_apart(alice):
    cases = [(rs(alice), WEB, True), (rs(alice, azp="claude"), "claude", False), (hs(alice, "bot"), "bot", False),
             # The web page's claims do not help a token that the sign-in service did not sign.
             (hs(alice, "bot", iss=ISSUER, azp=WEB, preferred_username=alice), "bot", False)]
    for token, name, is_person in cases:
        r = Caller(alice, token).get("/v1/whoami")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body.pop("request_id")
        assert body == {"person": alice, "agent": name, "is_person": is_person}


def page_calls():
    """Every address below /ui/ that the scripts of the web page call."""
    scripts = re.findall(r'src="(/ui/static/[^"]+\.js)', http.get(MAIN + "/").text)
    found = {p for s in scripts for p in re.findall(r"/ui/[\w/-]+", http.get(MAIN + s).text)}
    found = {p + "x" if p.endswith("/") else p for p in found if not p.startswith(("/ui/static", "/ui/config"))}
    assert "/ui/me" in found, "no page calls found: this test needs another way to find them"
    return sorted(found)


@pytest.mark.parametrize("paths", [page_calls, lambda: ["/ui/x-unknown", "/ui/static/../x-unknown"]], ids=["existing", "unknown"])
def test_agents_may_not_use_the_pages(paths, alice):
    agents = [hs(alice, "bot"), rs(alice, azp="claude"),
              hs(alice, "bot", azp=WEB, roles=["admin"], realm_access={"roles": ["admin"]})]
    for path in paths():
        for method in "GET", "POST":
            for token in agents:
                # As raw bytes: httpx would tidy up `..` itself.
                url = http.build_request("GET", MAIN).url.copy_with(raw_path=path.encode())
                r = record(alice, http.request(method, url, headers={"Authorization": f"Bearer {token}"},
                                               json=None if method == "GET" else {}))
                assert r.status_code == 403, f"{method} {path}: {r.status_code} {r.text}"


def test_the_page_settings_are_open_and_the_person_gets_in(alice):
    assert http.get(MAIN + "/ui/config").status_code == 200
    assert agent(alice).get("/ui/config").status_code == 200
    assert web(alice).get("/ui/x-unknown").status_code not in (401, 403)
