"""Read public web pages safely. A search result must never point the gateway at an internal address."""
import ipaddress
import re
import socket
import time
from concurrent.futures import ThreadPoolExecutor, wait
from html.parser import HTMLParser

import httpx

MAX_BYTES = 1_500_000
SKIP = {"script", "style", "nav", "footer", "header", "aside", "form", "noscript", "svg", "button", "select", "template",
        "iframe"}
BLOCK = {"p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "br", "section", "article", "table", "dt", "dd"}
pool = ThreadPoolExecutor(8)
afterwards = ThreadPoolExecutor(1)  # work nobody waits for, so it never stands in front of a search


def public_address(host: str) -> str:
    """The IPv4 address to connect to. Refused if the name leads anywhere but the public internet."""
    found = {str(info[4][0]) for info in socket.getaddrinfo(host, None, socket.AF_INET, socket.SOCK_STREAM)}
    if not found or not all(ipaddress.ip_address(a).is_global and not ipaddress.ip_address(a).is_multicast for a in found):
        raise ValueError("not a public address")
    return min(found)


def get(url: str, kinds: tuple[str, ...] = ("text/html", "text/plain")) -> str:
    """HTML or text of one page. Each redirect is checked again, and we connect to the address that was checked."""
    end = time.monotonic() + 5  # for the whole page: the timeout below is only for one piece, and a page that drips never ends
    with httpx.Client(timeout=4, trust_env=False, follow_redirects=False) as http:
        for _ in range(4):
            u = httpx.URL(url)
            if u.scheme not in ("http", "https") or u.port not in (None, 80, 443) or u.userinfo:
                raise ValueError("address not allowed")
            pinned = u.copy_with(host=public_address(u.host))
            headers = {"Host": u.host, "User-Agent": "Mozilla/5.0 (compatible; need2know)", "Accept": ",".join(kinds)}
            with http.stream("GET", pinned, headers=headers, extensions={"sni_hostname": u.host}) as r:
                if r.is_redirect:
                    url = str(u.join(r.headers["location"]))
                    continue
                r.raise_for_status()
                if not r.headers.get("content-type", "").startswith(kinds):
                    raise ValueError("not a text page")
                body = b""
                for piece in r.iter_bytes():
                    body += piece
                    if len(body) > MAX_BYTES or time.monotonic() > end:
                        break
                return body.decode(r.charset_encoding or "utf-8", "replace")
    raise ValueError("too many redirects")


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.out: list[str] = []
        self.skipping: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in SKIP:
            self.skipping.append(tag)
        elif tag in BLOCK:
            self.out.append("\n")
        elif tag in ("td", "th"):
            self.out.append(" | ")

    def handle_endtag(self, tag):
        if tag in self.skipping:
            while self.skipping.pop() != tag:
                pass
        elif tag in BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        if not self.skipping:
            self.out.append(data)


def passages(page: str, size: int = 700) -> list[str]:
    """Readable text in pieces of about `size` characters."""
    parser = _Text()
    parser.feed(page)
    lines = [re.sub(r"\s+", " ", x).strip(" |") for x in "".join(parser.out).split("\n")]
    out, piece = [], ""
    for line in (x for x in lines if len(x) > 2):
        if piece and len(piece) + len(line) > size:
            out.append(piece)
            piece = ""
        piece = f"{piece} {line[:size]}".strip()
    return [*out, piece] if piece else out


def _read(url: str) -> list[str]:
    try:
        return passages(get(url))
    except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError, LookupError):
        return []  # its search excerpt is still there


def read_all(urls: list[str], seconds: float = 5) -> dict[str, list[str]]:
    """Several pages at once. A slow page is left out, so it cannot hold up the answer."""
    jobs = {pool.submit(_read, url): url for url in urls}
    done, late = wait(jobs, timeout=seconds)
    for job in late:
        job.cancel()
    return {jobs[job]: job.result() for job in done}
