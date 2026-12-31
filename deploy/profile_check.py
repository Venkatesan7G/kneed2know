"""Where does the time of an answer go? The same questions every time, asked one after the other while py-spy samples the gateway.

Writes OUT.json (times per step, model tokens, CPU, memory, GPU) and OUT.folded (stacks on the wall clock, waiting included, in
samples of 10 ms, only threads that work on a question). Compare two runs with the same --seed. Uses no web search: that is the
internet's speed, not ours. The fixed seed keeps the questions equal; it does not make the model's wording equal.
  sudo -E env PATH="$PATH" python deploy/profile_check.py OUT [--n 12] [--seed 1] [--at-once 1] [--during "python deploy/answer_check.py"] [--questions FILE] [--show NAME]
Needs start.sh running, DEMO_PASSWORD, py-spy, and root (py-spy reads another process). In WSL set
NVIDIA_SMI=/mnt/c/Windows/System32/nvidia-smi.exe: a second nvidia-smi inside WSL can hang in the driver until WSL restarts.
"""
import argparse
import json
import os
import random
import re
import statistics
import subprocess
import threading
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor

import httpx

args = argparse.ArgumentParser()
args.add_argument("out")
args.add_argument("--n", type=int, default=12)
args.add_argument("--seed", type=int, default=1)
args.add_argument("--at-once", type=int, default=1)
args.add_argument("--during", help="run this command instead of the questions, such as another check, and record that")
args.add_argument("--questions", metavar="FILE", help="the benchmark's questions.jsonl, for when Redwood is chosen in the demo")
args.add_argument("--show", metavar="NAME", help="also put the flame graph on the Traceability page, under this name")
a = args.parse_args()
APP, MODEL = "n2k-eval-app-1", "n2k-eval-ollama-1"


def sh(*cmd: str) -> str:
    done = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
    return done.stdout + done.stderr


def cgroup(name: str) -> dict:
    """CPU seconds used and lost to the CPU limit, and memory now."""
    out = sh("docker", "exec", name, "cat", "/sys/fs/cgroup/cpu.stat", "/sys/fs/cgroup/memory.current")
    stat = dict(line.split() for line in out.splitlines() if len(line.split()) == 2)
    return {"cpu_s": int(stat["usage_usec"]) / 1e6, "throttled_s": int(stat.get("throttled_usec", 0)) / 1e6,
            "memory_mb": int(out.split()[-1]) // 2**20}


def host_cpu() -> tuple[int, int]:
    with open("/proc/stat") as fh:
        ticks = [int(x) for x in fh.readline().split()[1:9]]
    return sum(ticks), ticks[3] + ticks[4]


token = httpx.post("http://localhost:8081/realms/need2know/protocol/openid-connect/token", data={
    "grant_type": "password", "client_id": "need2know-web", "username": "admin",
    "password": os.environ["DEMO_PASSWORD"]}).raise_for_status().json()["access_token"]
http = httpx.Client(base_url="http://localhost:8600", timeout=300, headers={"Authorization": f"Bearer {token}"})
if a.questions:
    with open(a.questions, encoding="utf-8") as fh:
        pool_of = [json.loads(line) for line in fh]
else:
    pool_of = http.get("/ui/demo/sets?persona=privileged").raise_for_status().json()["questions"]
r = random.Random(a.seed)
picked = r.sample(pool_of, min(a.n + 1, len(pool_of)))
warm, picked = picked[0], picked[1:]
todo = [("staff" if i % 3 == 2 else "privileged", q["question"]) for i, q in enumerate(picked)]


def ask(persona: str, question: str) -> dict:
    trace, start = f"profile-{time.time_ns()}", time.perf_counter()
    out = http.post("/ui/demo/ask", json={"persona": persona, "question": question}, headers={"X-Trace-Id": trace})
    ms = (time.perf_counter() - start) * 1000
    body = out.raise_for_status().json()
    return {"persona": persona, "question": question, "ms": ms, "answer": body["answer"],
            "sources": [s["doc_id"] for s in body.get("sources", [])], "request_id": body["request_id"]}


ask("privileged", warm["question"])  # not counted: loads what is loaded once
# a laptop lowers its GPU power limit by itself, which changes every number here, so clock and limit are part of the result
GPU = ("clocks.sm", "power.draw", "enforced.power.limit", "utilization.gpu", "memory.used", "temperature.gpu")
gpu: list[list[float]] = []
stop = threading.Event()


def watch_gpu() -> None:
    while not stop.wait(1):
        out = sh(os.environ.get("NVIDIA_SMI", "nvidia-smi"), f"--query-gpu={','.join(GPU)}", "--format=csv,noheader,nounits")
        found = [float(x) for x in re.findall(r"[\d.]+", out)]
        if len(found) == len(GPU):
            gpu.append(found)


pid = sh("docker", "inspect", "-f", "{{.State.Pid}}", APP).strip()
spy = subprocess.Popen([os.environ.get("PY_SPY", "py-spy"), "record", "-p", pid, "-r", "100", "--idle", "--threads", "--nonblocking",
                        "-f", "raw", "-o", f"{a.out}.raw", "-d", "3600"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
threading.Thread(target=watch_gpu, daemon=True).start()
time.sleep(1.5)
before, cpu0, since, start = {n: cgroup(n) for n in (APP, MODEL, "n2k-eval-db-1")}, host_cpu(), time.time(), time.perf_counter()
results: list[dict] = []
if a.during:
    with open(f"{a.out}.txt", "w") as fh:
        print("exit code", subprocess.run(a.during, shell=True, stdout=fh, stderr=subprocess.STDOUT, check=False).returncode)
else:
    with ThreadPoolExecutor(a.at_once) as pool:
        results = list(pool.map(lambda x: ask(*x), todo))
wall = time.perf_counter() - start
cpu1, after = host_cpu(), {n: cgroup(n) for n in before}
time.sleep(2)  # the access check runs beside the last answer
stop.set()
spy.send_signal(2)
print(spy.communicate(timeout=60)[0].decode()[-300:])

steps: dict[str, list[float]] = defaultdict(list)
traces = sh("docker", "exec", "n2k-eval-db-1", "psql", "-U", "postgres", "-d", "need2know", "-Atc",
            f"SELECT data FROM traces WHERE at > to_timestamp({since})")
for t in (json.loads(line) for line in traces.splitlines() if line.startswith("{")):
    for s in t["steps"]:
        steps[s["step"]].append(s["ms"])
    steps["whole answer"].append(t["ms"])
log = sh("docker", "logs", "--since", str(int(since)), MODEL)
timing = {"read": re.findall(r"prompt eval time =\s*([\d.]+) ms /\s*(\d+) tokens", log),
          "write": re.findall(r"(?<!prompt )\beval time =\s*([\d.]+) ms /\s*(\d+) tokens", log)}

folded: Counter[str] = Counter()
with open(f"{a.out}.raw") as fh:
    for line in fh:
        stack, _, n = line.rpartition(" ")
        frames = [f for f in stack.split(";") if not f.startswith(("thread (", "process "))]
        at = next((i for i, f in enumerate(frames) if re.match(r"(?:[\w.<>]+\.)?(demo_ask|answer|note_attempt) \(need2know", f)), None)
        if at is not None:
            folded[";".join(re.sub(r":\d+\)$", ")", f) for f in frames[at:])] += int(n)
os.remove(f"{a.out}.raw")
with open(f"{a.out}.folded", "w") as fh:
    fh.writelines(f"{k} {n}\n" for k, n in folded.most_common())

ms = sorted(steps["whole answer"])
total = {"questions": len(ms), "at_once": a.at_once, "wall_s": round(wall, 2), "median_ms": round(statistics.median(ms)),
         "slowest_ms": round(ms[-1]), "vm_cpu_percent": round(100 * (1 - (cpu1[1] - cpu0[1]) / max(cpu1[0] - cpu0[0], 1)))}
usage = {n: {"cpu_s": round(after[n]["cpu_s"] - before[n]["cpu_s"], 2),
             "throttled_s": round(after[n]["throttled_s"] - before[n]["throttled_s"], 2), "memory_mb": after[n]["memory_mb"]} for n in before}
model = {k: {"calls": len(v), "ms": round(sum(float(x) for x, _ in v)), "tokens": sum(int(y) for _, y in v)} for k, v in timing.items()}
with open(f"{a.out}.json", "w") as fh:
    json.dump({"total": total, "usage": usage, "model": model, "gpu": [dict(zip(GPU, x)) for x in gpu], "steps": steps, "results": results}, fh, indent=1)
print(total)
for k, v in sorted(steps.items(), key=lambda x: -sum(x[1])):
    print(f"{k:14} calls {len(v):3}  median {statistics.median(v):8.1f} ms  all {sum(v) / 1000:7.2f} s")
print("model", model)
print("usage", usage)
for name, seen in zip(GPU, zip(*gpu)):
    print(f"gpu {name:22} middle {statistics.median(seen):7.1f}  lowest {min(seen):7.1f}  highest {max(seen):7.1f}")
if a.show:
    middle = {name: statistics.median(seen) for name, seen in zip(GPU, zip(*gpu))}
    value = json.dumps({"name": a.show, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "folded": "".join(f"{k} {n}\n" for k, n in folded.most_common()),
                        "summary": {"total": total, "usage": usage, "model": model, "gpu": middle}})
    key = "profile:" + re.sub(r"[^\w .-]", "", a.show)
    subprocess.run(["docker", "exec", "-i", "n2k-eval-db-1", "psql", "-qU", "postgres", "-d", "need2know"], check=True, text=True,
                   input=f"INSERT INTO settings VALUES ('{key}', $profile${value}$profile$) ON CONFLICT (key) DO UPDATE SET value = excluded.value;")
    print("on the Traceability page as", a.show)
