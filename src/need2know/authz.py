"""Who may see what. OpenFGA decides; any failure to ask it raises Unavailable."""
import base64
import json
import os
import threading
from contextlib import nullcontext
from datetime import UTC, datetime

import httpx

STORE = "need2know"
MODEL = {
    "schema_version": "1.1",
    "type_definitions": [
        {"type": "person"},
        {"type": "container", "relations": {"viewer": {"this": {}}}, "metadata": {"relations": {"viewer": {
            "directly_related_user_types": [{"type": "person"}, {"type": "person", "condition": "not_expired"}]}}}},
    ],
    "conditions": {"not_expired": {
        "name": "not_expired", "expression": "current_time < expires_at",
        "parameters": {"current_time": {"type_name": "TYPE_NAME_TIMESTAMP"},
                       "expires_at": {"type_name": "TYPE_NAME_TIMESTAMP"}}}},
}


class Unavailable(Exception):
    pass


def encode(kind: str, name: str) -> str:
    """Container IDs are free text ('slack:#deal'); OpenFGA object IDs are not."""
    return f"{kind}:{base64.urlsafe_b64encode(name.encode()).decode().rstrip('=')}"


def decode(obj: str) -> str:
    raw = obj.split(":", 1)[1]
    return base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode()


class Permissions:
    def __init__(self, url: str, alone=nullcontext):
        self.alone = alone  # held while the store is looked for or made, against a second gateway doing the same
        key = os.environ.get("OPENFGA_KEY")
        self.http = httpx.Client(base_url=url, timeout=5, trust_env=False, headers={"Authorization": f"Bearer {key}"} if key else {})
        self.ids: tuple[str, str] | None = None  # (store, model), found on first use
        self.lock = threading.Lock()  # two requests must not each create a store

    def _send(self, method: str, path: str, **kw) -> httpx.Response:
        try:
            r = self.http.request(method, path, **kw)
            r.raise_for_status()
            return r
        except httpx.HTTPError as exc:
            raise Unavailable(str(exc)) from exc

    def _call(self, method: str, path: str, **kw) -> dict:
        try:
            return self._send(method, path, **kw).json()
        except ValueError as exc:
            raise Unavailable(str(exc)) from exc

    def _in_store(self, path: str, body: dict) -> httpx.Response:
        """POST inside our store. If OpenFGA no longer knows the store or model, set up again and retry once."""
        for retry in (True, False):
            store, model = self.setup()
            try:
                return self._send("POST", f"/stores/{store}/{path}", json={**body, "authorization_model_id": model})
            except Unavailable as exc:
                cause = exc.__cause__
                lost = isinstance(cause, httpx.HTTPStatusError) and cause.response.status_code in (400, 404)
                if not (retry and lost):
                    raise
                self.ids = None
        raise AssertionError("unreachable")

    def setup(self) -> tuple[str, str]:
        with self.lock:
            if self.ids:
                return self.ids
            with self.alone():
                return self._setup()

    def _setup(self) -> tuple[str, str]:
        if self.ids is None:
            found = self._call("GET", "/stores", params={"name": STORE}).get("stores")
            store = found[0]["id"] if found else self._call("POST", "/stores", json={"name": STORE})["id"]
            model = self._call("POST", f"/stores/{store}/authorization-models", json=MODEL)
            self.ids = (store, model["authorization_model_id"])
        return self.ids

    def _key(self, person: str, container: str) -> dict:
        return {"user": encode("person", person), "relation": "viewer", "object": encode("container", container)}

    def revoke(self, person: str, container: str) -> None:
        """Taking away what was never granted is not an error."""
        self._in_store("write", {"deletes": {"tuple_keys": [self._key(person, container)], "on_missing": "ignore"}})

    def grant(self, person: str, container: str, expires_at: datetime | None) -> None:
        self.revoke(person, container)  # a second grant replaces the first
        key = self._key(person, container)
        if expires_at:
            key["condition"] = {"name": "not_expired", "context": {"expires_at": expires_at.isoformat()}}
        self._in_store("write", {"writes": {"tuple_keys": [key]}})

    def ends(self, person: str) -> dict[str, str]:
        """When temporary access ends, by container. Only for showing it: `containers` decides."""
        found, token = {}, ""
        while True:
            page = self._in_store("read", {"tuple_key": {"user": encode("person", person), "object": "container:"},
                                           "page_size": 100, "continuation_token": token,
                                           "consistency": "HIGHER_CONSISTENCY"}).json()
            for key in (t["key"] for t in page.get("tuples", [])):
                if key.get("condition"):
                    found[decode(key["object"])] = key["condition"]["context"]["expires_at"]
            token = page.get("continuation_token", "")
            if not token:
                return found

    def containers(self, person: str) -> list[str]:
        """Every container the person may view right now."""
        # Streamed: plain ListObjects stops at 1000.
        # shortcut: stops at OpenFGA's list deadline (fewer results, never more); raise it if people have very many.
        r = self._in_store("streamed-list-objects", {
            "type": "container", "relation": "viewer", "user": encode("person", person),
            "consistency": "HIGHER_CONSISTENCY", "context": {"current_time": datetime.now(UTC).isoformat()}})
        try:
            return [decode(json.loads(line)["result"]["object"]) for line in r.text.splitlines() if line]
        except (ValueError, KeyError) as exc:  # an error line in the stream: a partial list is not an answer
            raise Unavailable(r.text[-200:]) from exc
