"""How busy the machine is. Numbers are for the whole VM, as the container sees them."""
import os
import threading
import time
from collections import deque

EVERY = 5  # seconds between samples
GPU_FILE = os.environ.get("GPU_FILE", "/run/gpu/now")
# shortcut: the last hour, in memory, gone after a restart; use Prometheus when longer history matters.
history: deque[dict] = deque(maxlen=3600 // EVERY)


def _cpu() -> tuple[int, int]:
    with open("/proc/stat") as fh:
        ticks = [int(x) for x in fh.readline().split()[1:9]]
    return sum(ticks), ticks[3] + ticks[4]


def watch() -> None:
    """Sample in the background, so the charts have a past and a page view costs nothing."""
    def loop():
        while True:
            history.append({"at": time.time(), **machine()})
            time.sleep(EVERY)
    threading.Thread(target=loop, daemon=True).start()


def machine() -> dict:
    out: dict = {"cpu_percent": None, "memory_used_gb": None, "memory_total_gb": None, "gpu": None}
    try:
        total, idle = _cpu()
        time.sleep(0.2)
        total2, idle2 = _cpu()
        out["cpu_percent"] = round(100 * (1 - (idle2 - idle) / max(total2 - total, 1)))
        with open("/proc/meminfo") as fh:
            mem = {line.split(":")[0]: int(line.split()[1]) for line in fh}
        out["memory_total_gb"] = round(mem["MemTotal"] / 1e6, 1)
        out["memory_used_gb"] = round((mem["MemTotal"] - mem["MemAvailable"]) / 1e6, 1)
    except (OSError, KeyError, ValueError):
        pass
    try:  # written by a helper container: the graphics driver can hang, and must not take the gateway with it
        if time.time() - os.path.getmtime(GPU_FILE) < 60:
            with open(GPU_FILE) as fh:
                use, used, total_mb, temp = (round(float(x)) for x in fh.read().split(","))
            out["gpu"] = {"percent": use, "memory_used_mb": used, "memory_total_mb": total_mb, "temperature_c": temp}
    except (OSError, ValueError):
        pass
    return out
