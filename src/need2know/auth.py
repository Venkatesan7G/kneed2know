"""Who is asking: the person and the agent acting for them. Anything unexpected is refused."""
import os
from typing import NamedTuple

import jwt

LEEWAY = 5  # seconds two clocks may differ
WEB_CLIENT = os.environ.get("WEB_CLIENT", "need2know-web")  # the sign-in of the web page


class Caller(NamedTuple):
    person: str
    agent: str


def verify(token: str, secret: str) -> Caller:
    """Raises jwt.InvalidTokenError for every bad token."""
    claims = jwt.decode(token, secret, algorithms=["HS256"], audience="need2know", leeway=LEEWAY,
                        options={"require": ["sub", "aud", "exp"]})
    person, act = claims["sub"], claims.get("act")
    agent = act.get("sub") if isinstance(act, dict) else None
    if not (isinstance(person, str) and person and isinstance(agent, str) and agent):
        raise jwt.InvalidTokenError("sub and act.sub are required")
    if agent == WEB_CLIENT:
        raise jwt.InvalidTokenError("only a sign-in can be the web page")
    return Caller(person, agent)


def is_person(who: Caller) -> bool:
    """The person themself at the web page, and not an agent acting for them. `verify` keeps that name for real sign-ins."""
    return who.agent == WEB_CLIENT


def verify_login(token: str, key, issuer: str) -> tuple[Caller, frozenset[str]]:
    """A Keycloak access token: the person, the app they signed in through, and their roles."""
    claims = jwt.decode(token, key, algorithms=["RS256"], audience="need2know", issuer=issuer, leeway=LEEWAY,
                        options={"require": ["sub", "aud", "exp", "iss"]})
    person, agent, act = claims.get("preferred_username"), claims.get("azp"), claims.get("act")
    if act is not None and agent:  # somebody acts for the person: an agent, and with both names it never equals WEB_CLIENT
        actor = act.get("sub") if isinstance(act, dict) else None
        agent = f"{agent}:{actor}" if actor and isinstance(actor, str) else None
    if not (isinstance(person, str) and person and isinstance(agent, str) and agent):
        raise jwt.InvalidTokenError("preferred_username and azp are required")
    access = claims.get("realm_access")
    roles = access.get("roles") if isinstance(access, dict) else None
    return Caller(person, agent), frozenset(r for r in roles or [] if isinstance(r, str))
