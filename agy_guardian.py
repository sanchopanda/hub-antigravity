"""Linux per-invocation supervisor; owns and reaps even detached descendants."""
import ctypes
import os
import signal
import subprocess
import sys
import threading
import time


def _proc(pid):
    try:
        with open(f"/proc/{pid}/stat") as f:
            fields = f.read().rsplit(") ", 1)[1].split()
        return int(fields[1]), fields[0], int(fields[19])
    except (OSError, ValueError, IndexError):
        return None


def _descendants():
    rows = {int(e.name): _proc(e.name) for e in os.scandir("/proc") if e.name.isdigit()}
    root = os.getpid()
    found = {root}
    while True:
        more = {pid for pid, row in rows.items() if row and row[0] in found and pid not in found}
        if not more:
            break
        found.update(more)
    return {pid: rows[pid] for pid in found - {root} if rows.get(pid)}


def _send(pid, identity, sig):
    # Recheck the start time to avoid signalling a reused PID; pidfd pins identity on Linux.
    fd = None
    try:
        if hasattr(os, "pidfd_open") and hasattr(signal, "pidfd_send_signal"):
            fd = os.pidfd_open(pid)
        current = _proc(pid)
        if current is None or current[2] != identity[2]:
            return
        if fd is not None:
            signal.pidfd_send_signal(fd, sig)
        else:
            os.kill(pid, sig)
    except ProcessLookupError:
        pass
    finally:
        if fd is not None:
            os.close(fd)


def _reap(child):
    if child.poll() is None:
        return
    while True:
        try:
            pid, _ = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return
        if not pid:
            return


def _clean(child):
    until = time.monotonic() + 0.5
    deadline = until + 2.0
    while True:
        _reap(child)
        rows = _descendants()
        if not rows:
            return
        now = time.monotonic()
        sig = signal.SIGTERM if now < until else signal.SIGKILL
        for pid, identity in rows.items():
            if identity[1] != "Z":
                _send(pid, identity, sig)
        if now >= deadline:
            return
        time.sleep(0.025)


def supervise(argv, parent=None, stdio=False):
    stopping = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, lambda *_: stopping.set())
    expected_parent = parent if parent is not None else os.getppid()
    # Linux sends PDEATHSIG on exit of the creating thread, not necessarily the process.
    # Also poll the parent PID, so a short-lived worker thread cannot close a live MCP.
    signal.signal(signal.SIGUSR1, lambda *_: stopping.set() if os.getppid() != expected_parent else None)
    libc = ctypes.CDLL(None, use_errno=True)
    # Subreaper makes detached/orphaned descendants reparent here, never to an unrelated session.
    if libc.prctl(36, 1, 0, 0, 0) or libc.prctl(1, signal.SIGUSR1, 0, 0, 0):
        return 125
    if os.getppid() != expected_parent or expected_parent == 1 or stopping.is_set():
        return 125
    child = subprocess.Popen(argv, stdin=subprocess.PIPE if stdio else None)
    if stdio:
        def forward():
            try:
                while True:
                    data = os.read(0, 65536)
                    if not data:
                        break
                    child.stdin.write(data)
                    child.stdin.flush()
            except (OSError, ValueError):
                pass
            finally:
                stopping.set()
        threading.Thread(target=forward, daemon=True).start()
    try:
        while child.poll() is None and os.getppid() == expected_parent and not stopping.wait(0.05):
            pass
    finally:
        _clean(child)
    rc = child.poll()
    return 125 if rc is None else (rc if rc >= 0 else 128 - rc)


if __name__ == "__main__":
    # Parent PID is passed by the agy manager; a stdio MCP may be launched directly by Codex.
    if sys.argv[1] == "--stdio":
        raise SystemExit(supervise(sys.argv[2:], stdio=True))
    raise SystemExit(supervise(sys.argv[2:], parent=int(sys.argv[1])))
