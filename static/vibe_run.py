"""Run a command locally and write an importable Vibe Tracker experiment."""
import argparse
import hashlib
from importlib import metadata
import platform
from collections import deque
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time
import uuid


SECRET = re.compile(r"(?i)(?:[\w.-]*(?:token|secret|password|passwd|api[-_]?key|credential)|authorization)(?:\s*[:=]\s*|\s+)(?:bearer\s+)?\S+")
METRIC = re.compile(r"(?<![\w.-])([A-Za-z][\w./-]{0,47})\s*[:=]\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?%?)(?![\w.])")


def redact(text):
    text = SECRET.sub("[redacted]", text)
    text = re.sub(r"(?i)bearer\s+\S+|://[^/\s@]+@|\b(?:sk-|ghp_|github_pat_)[\w-]+", "[redacted]", text)
    return text


def revision():
    def git(*args):
        return subprocess.check_output(["git", *args], stderr=subprocess.DEVNULL, timeout=5).decode().strip()
    try:
        sha = git("rev-parse", "HEAD")
        return sha + (" (dirty)" if git("status", "--porcelain") else "")
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return ""


def command_label(command):
    safe = []
    hide = False
    for arg in command:
        if hide:
            safe.append("***")
            hide = False
        elif re.search(r"(?i)token|secret|passw|api[-_]?key|credential|authorization", arg.partition("=")[0]):
            hide = "=" not in arg
            safe.append("[redacted]")
        else:
            safe.append(redact(arg))
    return subprocess.list2cmdline(safe) if os.name == "nt" else shlex.join(safe)


def environment():
    info = [f"Tracker Python {platform.python_version()} · {platform.system()} {platform.release()} · {platform.machine()}"]
    try:
        gpu = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader"],
            stderr=subprocess.DEVNULL, timeout=5,
        ).decode(errors="replace").strip()
    except (OSError, subprocess.SubprocessError):
        gpu = "unavailable"
    info.append("NVIDIA GPU: " + gpu)
    packages = sorted({f"{d.metadata['Name']}=={d.version}" for d in metadata.distributions() if d.metadata.get("Name")})
    text = "\n".join(info + packages)
    return text if len(text) <= 32000 else text[:31980] + "\n[truncated]"


def dataset_label(label, path):
    if not path:
        return label[:1000]
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return f"{label[:600]} {path.name[:255]} SHA256={digest.hexdigest()}".strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--title", default="")
    parser.add_argument("--question", default="")
    parser.add_argument("--hypothesis", default="")
    parser.add_argument("--dataset", default="", help="Dataset name and version")
    parser.add_argument("--data-file", type=Path, help="Hash one data file or manifest before running")
    parser.add_argument("--out", type=Path, default=Path.home() / "vibe-runs")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    cmd = args.command
    if cmd[:1] == ["--"]:
        cmd = cmd[1:]
    if not cmd:
        parser.error("Example: python vibe_run.py -- python train.py --lr 0.001")

    args.out.mkdir(parents=True, exist_ok=True)
    sha = revision()
    dataset = dataset_label(args.dataset, args.data_file)
    runtime = environment()
    started = datetime.now(timezone.utc)
    clock = time.monotonic()
    tail = deque(maxlen=30)
    metrics = deque(maxlen=100)
    # Keep the user's terminal output, but bound the saved log and metric history.
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, errors="replace") as process:
        for line in process.stdout:
            sys.stdout.write(line)
            sys.stdout.flush()
            clean = redact(line.rstrip())
            tail.append(clean[-500:])
            for name, number in METRIC.findall(clean):
                metrics.append(f"{name}={number}")
        code = process.wait()
    elapsed = time.monotonic() - clock
    label = command_label(cmd)
    record = {
        "format": "vibe-run-v1",
        "title": (args.title.strip() or Path(cmd[0]).name + " · " + started.isoformat())[:160],
        "question": args.question[:2000], "hypothesis": args.hypothesis[:500],
        "revision": sha,
        "failed": code != 0, "dataset": dataset, "environment": runtime,
        "conditions": f"{started.isoformat()}\n{elapsed:.3f} s · exit={code}\n{label}"[:4000],
        "results": "\n".join(metrics)[-4000:],
        "notes": "\n".join(tail)[-4000:],
    }
    path = args.out / (started.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:8] + ".json")
    with path.open("x", encoding="utf-8") as file:
        json.dump(record, file, ensure_ascii=False, indent=2)
    print(f"\nVibe Tracker: {path}", file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
