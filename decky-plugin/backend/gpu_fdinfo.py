"""GPU busy % from amdgpu's per-process DRM 'fdinfo' counters.

This is the same source nvtop and amdgpu_top use. Every process that has the
GPU open publishes cumulative engine time (nanoseconds) in
/proc/<pid>/fdinfo/<fd>. Summing the change between two samples and dividing
by the wall time gives the GPU's busy share. It does not depend on
gpu_busy_percent or gpu_metrics, so it works on kernels where those are
unsupported or scrambled by the 8-core unlock.

Reading /proc/*/fdinfo for every open file of every process is far too slow
while a Proton game runs (tens of thousands of descriptors), so DRM files are
found with readlink only, cached per process, and re-searched occasionally.
"""
import os
import threading
import time

REDISCOVER_S = 15.0       # look for new processes this often
YOUNG_PROCESS_S = 120.0   # a new process may open the GPU a moment after start
FULL_RESCAN_S = 300.0     # forget the cache entirely this often


def _parse(text):
    """(client id, summed engine ns) for an amdgpu fdinfo, else None."""
    client, total, ok = None, 0, False
    for line in text.splitlines():
        if line.startswith("drm-driver:"):
            ok = line.partition(":")[2].strip() == "amdgpu"
        elif line.startswith("drm-client-id:"):
            client = line.partition(":")[2].strip() or None
        elif line.startswith("drm-engine-") and not line.startswith("drm-engine-capacity-"):
            fields = line.partition(":")[2].split()
            if len(fields) >= 2 and fields[1] == "ns" and fields[0].isdigit():
                total += int(fields[0])
    return (client, total) if ok else None


class FdinfoSampler:
    def __init__(self, proc="/proc"):
        self._proc = proc
        self._lock = threading.Lock()
        self._paths = []
        self._by_pid = {}          # pid -> (start seconds after boot, [fdinfo paths])
        self._found_at = None
        self._full_at = None
        self._prev = None
        self._prev_t = None

    def _read(self, path):
        try:
            with open(path, encoding="utf-8", errors="ignore") as fh:
                return fh.read()
        except OSError:
            return None

    def _started(self, pid):
        text = self._read(f"{self._proc}/{pid}/stat")
        if not text:
            return None
        f = text.rpartition(")")[2].split()
        try:
            return int(f[19]) / os.sysconf("SC_CLK_TCK")
        except (IndexError, ValueError, OSError):
            return None

    def _scan(self, pid):
        out, fd_dir = [], f"{self._proc}/{pid}/fd"
        try:
            fds = os.listdir(fd_dir)
        except OSError:
            return out
        for fd in fds:
            try:
                if os.readlink(f"{fd_dir}/{fd}").startswith("/dev/dri/"):
                    out.append(f"{self._proc}/{pid}/fdinfo/{fd}")
            except OSError:
                continue
        return out

    def _discover(self, now):
        try:
            pids = [n for n in os.listdir(self._proc) if n.isdigit()]
        except OSError:
            return []
        if self._full_at is None or now - self._full_at >= FULL_RESCAN_S:
            self._full_at = now
            self._by_pid = {}
        up = self._read(f"{self._proc}/uptime")
        try:
            uptime = float(up.split()[0]) if up else None
        except (IndexError, ValueError):
            uptime = None
        fresh = {}
        for pid in pids:
            known = self._by_pid.get(pid)
            if known is None:
                fresh[pid] = (self._started(pid), self._scan(pid))
                continue
            started, paths = known
            young = (started is not None and uptime is not None
                     and uptime - started < YOUNG_PROCESS_S)
            fresh[pid] = (started, self._scan(pid)) if (not paths and young) else known
        self._by_pid = fresh
        return [p for _s, paths in fresh.values() for p in paths]

    def _counters(self, now):
        if self._found_at is None or now - self._found_at >= REDISCOVER_S:
            self._paths = self._discover(now)
            self._found_at = now
        counters, alive = {}, []
        for path in self._paths:
            text = self._read(path)
            if text is None:
                continue
            alive.append(path)
            parsed = _parse(text)
            if parsed is None:
                continue
            client, total = parsed
            key = client or path
            counters[key] = max(counters.get(key, 0), total)
        self._paths = alive
        return counters

    def busy_percent(self):
        """GPU busy 0-100, or None (first call, or no GPU clients visible)."""
        with self._lock:
            now = time.monotonic()
            cur = self._counters(now)
            prev, prev_t = self._prev, self._prev_t
            self._prev, self._prev_t = cur, now
            if prev is None or not cur:
                return None
            elapsed = (now - prev_t) * 1e9
            if elapsed <= 0:
                return None
            # Only clients seen in both samples count: one that appears or
            # exits between reads is neither a spike nor a drop.
            delta = sum(max(0, cur[c] - prev[c]) for c in prev if c in cur)
            return float(max(0, min(100, round(delta / elapsed * 100))))
