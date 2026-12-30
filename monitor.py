"""Read-only 3 second snapshot on Linux x86-64 with the i915 driver (run as root)."""

import ctypes
import json
import os
import platform
import struct
import time
import urllib.request
from pathlib import Path

if platform.system() != "Linux" or platform.machine() != "x86_64":
    raise SystemExit("Requires Linux x86-64 and i915")


def status():
    return json.load(urllib.request.urlopen("http://127.0.0.1:18765/status", timeout=3))


print("start", status())


def cpu():
    return list(map(int, open("/proc/stat").readline().split()[1:9]))


lib = ctypes.CDLL(None, use_errno=True)
fds = {}
for k in ["vcs0", "vecs0", "rcs0", "bcs0"]:
    p = Path("/sys/devices/i915")
    c = int((p / "events" / (k + "-busy")).read_text().split("=")[1], 0)
    attr = struct.pack("IIQ", int((p / "type").read_text()), 112, c) + bytes(96)
    fd = lib.syscall(298, attr, -1, 0, -1, 0)
    if fd >= 0:
        fds[k] = fd
    else:
        print("errno", ctypes.get_errno())


def sample():
    return {k: struct.unpack("Q", os.read(v, 8))[0] for k, v in fds.items()}


x = cpu()
start = time.monotonic()
a = sample()
time.sleep(3)
b = sample()
dt = time.monotonic() - start
d = [i - j for i, j in zip(cpu(), x)]
print(
    "CPU",
    round(100 * (1 - (d[3] + d[4]) / sum(d)), 2),
    "GPU",
    {k: round((b[k] - a[k]) / dt / 1e7, 3) for k in a},
)
print("end", status())
