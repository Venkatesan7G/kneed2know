"""What each request did, step by step. For people to look at; the audit log is the record of truth."""
import hashlib
import logging
import os
import sys
import threading
import time
from collections import OrderedDict, defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path

from need2know import metrics

live: OrderedDict[tuple[str, str], dict] = OrderedDict()  # recent requests, so a page can watch one run


HERE = Path(__file__).parent
EVERY = 0.01  # seconds between two looks at a running answer
# tells runs of different code apart when they are compared
VERSION = hashlib.sha256(b"".join(p.read_bytes() for p in sorted(HERE.rglob("*.py")))).hexdigest()[:7]
current: ContextVar["Trace | None"] = ContextVar("trace", default=None)
running: dict[int, "Trace"] = {}  # by thread: an answer is made in one thread from start to end
helpers: dict[int, tuple["Trace", str, list[float]]] = {}  # threads that work on a part of it at the same time, and when they were last seen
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
            calls.append(f"{code.co_qualname} ({file}:{code.co_firstlineno})")
        frame = frame.f_back
    return ";".join(reversed(calls))


def resources() -> dict[str, int]:
    """Memory of the gateway and load of the graphics card. The card is shared by everything on the machine."""
    out = {}
    try:
        out["memory_mb"] = int(Path("/proc/self/statm").read_text().split()[1]) * 4096 // 1_000_000
        if time.time() - os.path.getmtime(metrics.GPU_FILE) < 10:
            use, used, total, _ = (round(float(x)) for x in Path(metrics.GPU_FILE).read_text().split(","))
            out.update(gpu_percent=use, gpu_memory_mb=used, gpu_total_mb=total)
    except (OSError, ValueError):
        pass
    return out


@contextmanager
def part(name: str):
    """A thread that works on one part of an answer, beside the others."""
    me = threading.get_ident()
    if t := current.get():
        with work:
            helpers[me] = (t, name, [time.perf_counter()])
    try:
        yield
    finally:
        with work:
            helpers.pop(me, None)


def look() -> None:
    """One thread for all answers. It sleeps while nothing is asked."""
    sampled = 0.0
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
            for thread, (t, part, seen) in helpers.items():
                if thread in frames:
                    t.flame[f"{part};{where(frames[thread])}"] += (now - seen[0]) * 1000
                seen[0] = now
            del frames
            if now - sampled > 0.25:
                sampled, use = now, resources()
                for t in running.values():
                    t.peak = {k: max(v, t.peak.get(k, 0)) for k, v in use.items()}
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
        self.peak: dict[str, int] = {}
        self.busy = self.machine()
        current.set(self)
        with work:
            running[threading.get_ident()] = self
            work.notify()
        if trace_id:
            live[(person, trace_id[:64])] = self.data
            while len(live) > 200:
                live.popitem(last=False)

    @staticmethod
    def machine() -> tuple[int, int]:
        try:
            return metrics._cpu()
        except (OSError, ValueError, IndexError):
            return 0, 0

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
        total, idle = (a - b for a, b in zip(self.machine(), self.busy))
        if total > 0:  # of the whole machine: the database and the models work outside this program
            self.peak["cpu_percent"] = round(100 * (1 - idle / total))
        try:
            # not in `data`, which the person's own page reads while it runs. Processor time is of the whole app, so it only
            # belongs to this answer if no other one ran.
            save({**self.data, "version": VERSION, "calls": self.calls, "peak": self.peak, "cpu_ms": round((time.process_time() - self.cpu) * 1000) if self.alone else None,
                  "flame": {k: round(v, 1) for k, v in self.flame.items()}})
        except Exception:  # a lost trace must not lose the answer
            logging.getLogger(__name__).exception("trace not saved")
