"""The few user operations the admin page needs, through Keycloak's admin API."""
import time

import httpx

from need2know.authz import Unavailable

# "demo" only opens the Live demo page; it gives no reading rights (access.py ignores it)
ROLES = ("admin", "privileged", "sales", "demo")


class Keycloak:
    def __init__(self, url: str, secret: str):
        self.url, self.secret = url.rstrip("/"), secret
        self.asked: dict[str, tuple[float, frozenset[str]]] = {}

    def _call(self, method: str, path: str, **kw):
        try:
            t = httpx.post(f"{self.url}/realms/need2know/protocol/openid-connect/token", timeout=10, data={
                "grant_type": "client_credentials", "client_id": "need2know-admin", "client_secret": self.secret})
            t.raise_for_status()
            r = httpx.request(method, f"{self.url}/admin/realms/need2know{path}", timeout=10,
                              headers={"Authorization": f"Bearer {t.json()['access_token']}"}, **kw)
            if r.status_code == 409:
                raise ValueError("that user already exists")
            if r.status_code == 400:
                raise ValueError("Keycloak refused these values")
            r.raise_for_status()
            return r.json() if r.content else None
        except (httpx.HTTPError, KeyError) as exc:
            raise Unavailable("identity provider") from exc

    def users(self) -> list[dict]:
        out = []
        for u in self._call("GET", "/users", params={"max": 500}):
            mapped = self._call("GET", f"/users/{u['id']}/role-mappings/realm")
            out.append({"id": u["id"], "username": u["username"], "enabled": u.get("enabled", True),
                        "roles": sorted(r["name"] for r in mapped if r["name"] in ROLES)})
        return out

    def find(self, username: str) -> dict:
        for u in self.users():
            if u["username"] == username:
                return u
        raise ValueError("no such user")

    def roles_now(self, username: str) -> frozenset[str]:
        """The roles this person holds at this moment, at most 10 seconds old. None for a disabled or deleted account."""
        at, roles = self.asked.get(username, (0.0, frozenset()))
        if not at or time.monotonic() - at > 10:
            at = time.monotonic()
            user = next((u for u in self._call("GET", "/users", params={"username": username, "exact": "true"})
                         if u["username"] == username and u["enabled"]), None)
            # with the roles that come from a group or another role, as in the token
            held = self._call("GET", f"/users/{user['id']}/role-mappings/realm/composite") if user else []
            roles = frozenset(r["name"] for r in held)
            self.asked[username] = at, roles
        return roles

    def create(self, username: str, password: str) -> None:
        self._call("POST", "/users", json={
            "username": username, "enabled": True, "firstName": username, "lastName": "User",
            "email": f"{username}@example.com", "emailVerified": True,
            "credentials": [{"type": "password", "value": password, "temporary": False}]})

    def set_roles(self, user: dict, roles: set[str]) -> None:
        for method, names in (("POST", roles - set(user["roles"])), ("DELETE", set(user["roles"]) - roles)):
            if names:
                reps = [self._call("GET", f"/roles/{n}") for n in sorted(names)]
                self._call(method, f"/users/{user['id']}/role-mappings/realm", json=reps)

    def delete(self, user: dict) -> None:
        self._call("DELETE", f"/users/{user['id']}")
