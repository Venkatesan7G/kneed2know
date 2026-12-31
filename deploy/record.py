"""Forward model calls to the URL in argv[1] and print every request body, as the outside provider would see it."""
import sys
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Record(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        print("RECEIVED", body.decode(), flush=True)
        forward = urllib.request.Request(sys.argv[1] + self.path, body, {"Content-Type": "application/json"})
        with urllib.request.urlopen(forward, timeout=600) as r:
            status, out = r.status, r.read()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(out)


ThreadingHTTPServer(("0.0.0.0", 9000), Record).serve_forever()
