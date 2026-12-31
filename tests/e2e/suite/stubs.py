"""Stand-ins for everything the gateway talks to. Each records exactly what it received."""
import json
import threading
from email import message_from_bytes, policy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import jwt
from aiosmtpd.controller import Controller
from cryptography.hazmat.primitives.asymmetric import rsa

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
KID = "e2e-key"
local, external, searches = [], [], []  # raw request text, in order of arrival


class Handler(BaseHTTPRequestHandler):
    def reply(self, body):
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def body(self):
        return self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()

    def log_message(self, *_):
        pass


class Keys(Handler):
    def do_GET(self):
        jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key()))
        self.reply({"keys": [{**jwk, "kid": KID, "alg": "RS256", "use": "sig"}]})


def model(seen):
    class Model(Handler):
        def do_POST(self):
            raw = self.body()
            seen.append(raw)
            asked = json.loads(raw)
            # The answer repeats what it was given: text that should not have been in it comes out again.
            text = "\n".join(str(m["content"]) for m in asked["messages"] if m["role"] != "system")
            self.reply({"id": "x", "object": "chat.completion", "created": 0, "model": asked.get("model"),
                        "choices": [{"index": 0, "finish_reason": "stop",
                                     "message": {"role": "assistant", "content": "Stub [1]: " + text}}],
                        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}})
    return Model


class Search(Handler):
    def answer(self, query):
        searches.append(query)
        self.reply({"query": query, "number_of_results": 1, "results": [
            {"title": "Stub page", "url": "https://web.example/page", "content": "A stub page about the weather.",
             "engine": "stub", "score": 1.0}]})

    def do_GET(self):
        self.answer(self.path)

    def do_POST(self):
        self.answer(self.path + "?" + self.body())


class Mail:
    """`mode`: ok; reject = refuse the message; drop = take the message, then hang up without an answer."""
    mode = "ok"

    def __init__(self):
        self.received = []  # one entry per attempt, also the failed ones

    async def handle_DATA(self, server, session, envelope):
        self.received.append({"from": envelope.mail_from, "to": envelope.rcpt_tos, "raw": envelope.content,
                              "msg": message_from_bytes(envelope.content, policy=policy.default)})
        if self.mode == "reject":
            return "554 no"
        if self.mode == "drop":
            server.transport.close()
        return "250 OK"


mail = Mail()


def query_of(path):
    return parse_qs(urlsplit(path).query).get("q", [""])[0]


def start():
    for port, handler in (9000, Keys), (9001, model(local)), (9002, model(external)), (9003, Search):
        threading.Thread(target=ThreadingHTTPServer(("0.0.0.0", port), handler).serve_forever, daemon=True).start()
    Controller(mail, hostname="0.0.0.0", port=2525).start()
