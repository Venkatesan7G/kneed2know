"""What each request did, step by step. For people to look at; the audit log is the record of truth."""
import hashlib
import logging
import sys
import threading
import time
from collections import OrderedDict, defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path

live: OrderedDict[tuple[str, str], dict] = OrderedDict()  # recent requests, so a page can watch one run


HERE = Path(__file__).parent
EVERY = 0.01  # seconds between two looks at a running answer
# tells runs of different code apart when they are compared
VERSION = hashlib.sha256(b"".join(p.read_bytes() for p in sorted(HERE.rglob("*.py")))).hexdigest()[:7]
current: ContextVar["Trace | None"] = ContextVar("trace", default=None)
running: dict[int, "Trace"] = {}  # by thread: an answer is made in one thread from start to end
work = threading.Condition()


@lru_cache(maxsize=1000)
def named(filename: str) -> tuple[bool, str]:
    """Is this file ours, and its short name."""
    path = Path(filename)
    own = path.is_relative_to(HERE)
    return own, path.relative_to(HERE.parent).as_posix() if own else "/".join(path.parts[-2:])


def where(frame) -> str:
    """The calls of our own code down to this one, plus the library call it waits in. Function names only, no values."""
    calls: list[str] = []
    while frame:
        code = frame.f_code
        own, file = named(code.co_filename)
        if own or not calls:
            calls.append(f"{code.co_qualname} ({file})")
        frame = frame.f_back
    return ";".join(reversed(calls))


def look() -> None:
    """One thread for all answers. It sleeps while nothing is asked."""
    while True:
        with work:
            while not running:
                work.wait()
            frames = sys._current_frames()
            now = time.perf_counter()
            for thread, t in running.items():
                t.alone = t.alone and len(running) == 1
                if thread in frames:
                    t.flame[where(frames[thread])] += (now - t.looked) * 1000  # the real time since the last look, not 10 ms
                t.looked = now
            del frames
        time.sleep(EVERY)


threading.Thread(target=look, daemon=True).start()


def model_call(tokens_read: int, tokens_written: int, ms: float) -> None:
    """What one call of a model took, noted with the answer it belongs to."""
    if t := current.get():
        step = next((s["step"] for s in reversed(t.data["steps"]) if s["state"] == "running"), "suggest")
        t.calls.append({"step": step, "read": tokens_read, "written": tokens_written, "ms": round(ms)})


class Stopped(Exception):
    """The person pressed Stop."""


class Trace:
    def __init__(self, person: str, agent: str, question: str, trace_id: str = ""):
        self.started = time.perf_counter()
        self.data: dict = {"person": person, "agent": agent, "question": question, "steps": [], "done": False}
        self.calls: list[dict] = []
        self.flame: defaultdict[str, float] = defaultdict(float)
        self.looked, self.alone, self.cpu = self.started, True, time.process_time()
        current.set(self)
        with work:
            running[threading.get_ident()] = self
            work.notify()
        if trace_id:
            live[(person, trace_id[:64])] = self.data
            while len(live) > 200:
                live.popitem(last=False)

    @contextmanager
    def step(self, name: str):
        # shortcut: a model call that already runs is finished first; cancel the request to Ollama if that is too slow
        if self.data.get("stop") and name != "audit":  # an answer that is already made is still recorded
            raise Stopped
        start = time.perf_counter()
        entry: dict = {"step": name, "state": "running", "start": round((start - self.started) * 1000, 1)}
        self.data["steps"].append(entry)
        try:
            yield entry
            entry["state"] = "done"
        except BaseException:
            entry["state"] = "failed"
            raise
        finally:
            entry["ms"] = round((time.perf_counter() - start) * 1000, 1)

    def finish(self, save) -> None:
        with work:
            running.pop(threading.get_ident(), None)
        self.data["ms"] = round((time.perf_counter() - self.started) * 1000)
        self.data["failed"] = any(s["state"] == "failed" for s in self.data["steps"])
        self.data["done"] = True
        try:
            # not in `data`, which the person's own page reads while it runs. Processor time is of the whole app, so it only
            # belongs to this answer if no other one ran.
            save({**self.data, "version": VERSION, "calls": self.calls, "cpu_ms": round((time.process_time() - self.cpu) * 1000) if self.alone else None,
                  "flame": {k: round(v, 1) for k, v in self.flame.items()}})
        except Exception:  # a lost trace must not lose the answer
            logging.getLogger(__name__).exception("trace not saved")
