"""Persistent receiver preferences and read-only Linux telemetry."""

import json
import os
import re
import time
from html import unescape
from pathlib import Path
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET

CORES = (
    sorted(os.sched_getaffinity(0))
    if hasattr(os, "sched_getaffinity")
    else list(range(os.cpu_count() or 1))
)
PATH = Path(os.getenv("CONFIG_PATH", "/settings/options.json"))
DEFAULT = dict(
    name=os.getenv("RECEIVER_NAME") or "CastFerry",
    codec=os.getenv("CODEC", "h264"),
    rate=int(os.getenv("MBPS", "12")),
    height=1080,
    fps=60,
    cores=len(CORES),
    copy=os.getenv("COPY", "yes") == "yes",
    fallback=True,
    audio=192,
)


def checked(data):
    cfg = {**DEFAULT, **data}
    if set(cfg) != set(DEFAULT):
        raise ValueError()
    for k, v in DEFAULT.items():
        if type(cfg[k]) != type(v):
            raise ValueError(k)
    cfg["name"] = cfg["name"].strip()
    if not (1 <= len(cfg["name"]) <= 32 and cfg["name"].isprintable()):
        raise ValueError("name")
    if cfg["codec"] not in ["h264", "hevc"] or not 2 <= cfg["rate"] <= 40:
        raise ValueError("codec")
    if cfg["height"] not in (480, 720, 1080) or cfg["fps"] not in (24, 25, 30, 50, 60):
        raise ValueError("size")
    if not 1 <= cfg["cores"] <= len(CORES) or cfg["audio"] not in (96, 128, 192, 256):
        raise ValueError("limit")
    return cfg


def save(data):
    cfg = checked(data)
    tmp = PATH.with_suffix(".new")
    tmp.write_text(json.dumps(cfg))
    tmp.replace(PATH)
    return cfg


def load():
    try:
        return checked(json.loads(PATH.read_text()))
    except (OSError, ValueError):
        return checked({})


def title(metadata, uri):
    try:
        doc = ET.fromstring(metadata)
        name = doc.findtext(".//{*}title", "").strip()
        if name and "://" not in name:
            return unescape(name)[:96]
    except (ValueError, ET.ParseError):
        pass
    host = urlsplit(uri).hostname or ""
    for suffix, label in [
        ("bilivideo.com", "哔哩哔哩"),
        ("xfyvideo.online", "咕噜咕噜"),
        ("iqiyi.com", "爱奇艺"),
    ]:
        if host.endswith(suffix):
            return label + "  ·  未提供片名"
    return host or "未命名视频"


def cpu():
    return list(map(int, Path("/proc/stat").read_text().splitlines()[0].split()[1:9]))


def video(pid):
    if not pid:
        return None
    for f in Path("/proc/" + str(pid) + "/fdinfo").glob("*"):
        try:
            m = re.search(r"drm-engine-video:\s+(\d+) ns", f.read_text())
            if m:
                return int(m[1])
        except OSError:
            pass
    return None


def memory():
    for name in ("memory.current", "memory/memory.usage_in_bytes"):
        try:
            return int((Path("/sys/fs/cgroup") / name).read_text()) // 1048576
        except (OSError, ValueError):
            pass
    return None


stats = {}


def sample(session):
    prev = cpu()
    last = None
    while True:
        proc = session.proc
        pid = proc.pid if proc and proc.poll() is None else None
        counter = video(pid)
        now = time.monotonic()
        current = cpu()
        d = [x - y for x, y in zip(current, prev)]
        prev = current
        busy = None if pid else 0
        if last and counter is not None and last[0] == pid and last[1] is not None:
            busy = round(
                min(100, max(0, (counter - last[1]) / (now - last[2]) / 1e7)), 1
            )
        last = pid, counter, now
        stats.update(
            cpu=round(100 * (1 - (d[3] + d[4]) / max(1, sum(d))), 1),
            gpu=busy,
            ram=memory(),
            cores=len(CORES),
        )
        time.sleep(1)


def pin(p, count):
    try:
        for t in Path("/proc/" + str(p.pid) + "/task").iterdir():
            os.sched_setaffinity(int(t.name), CORES[:count])
    except ProcessLookupError:
        pass
