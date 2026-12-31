import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from need2know.auth import is_person, verify_login

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
ISSUER = "http://localhost:8081/realms/need2know"


def token(**claims):
    base = {"sub": "1", "preferred_username": "sam", "azp": "need2know-web", "aud": "need2know", "iss": ISSUER,
            "exp": time.time() + 60, "realm_access": {"roles": ["sales"]}}
    return jwt.encode({**base, **claims}, KEY, algorithm="RS256")


def test_keycloak_token_gives_person_app_and_roles():
    assert verify_login(token(), KEY.public_key(), ISSUER) == (("sam", "need2know-web"), {"sales"})


def test_a_token_with_an_actor_is_an_agent():
    for actor in ("helper", "need2know-web"):
        who, _ = verify_login(token(act={"sub": actor}), KEY.public_key(), ISSUER)
        assert who == ("sam", f"need2know-web:{actor}") and not is_person(who)


@pytest.mark.parametrize("bad", [{"act": "x"}, {"act": {}}, {"act": {"sub": 5}}, {"iss": "http://evil"}, {"aud": "x"}, {"exp": 1}, {"preferred_username": ""},
                                 {"azp": None}])
def test_bad_login_token(bad):
    with pytest.raises(jwt.InvalidTokenError):
        verify_login(token(**bad), KEY.public_key(), ISSUER)


def test_clocks_may_differ_a_little():
    assert verify_login(token(exp=time.time() - 2), KEY.public_key(), ISSUER)
    with pytest.raises(jwt.ExpiredSignatureError):
        verify_login(token(exp=time.time() - 30), KEY.public_key(), ISSUER)
