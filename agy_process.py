"""Own the complete process group of each agy invocation (Linux/macOS)."""
import atexit
import os
import signal
import subprocess
import sys
import threading
import time

_GRACE = 0.5
_children = set()
_children_lock = threading.Lock()
_stopping = False


def _groups(child):
    groups = {child.pid}
    # Linux subprocesses may create their own process group (e.g. npm), but still
    # belong to the isolated OS session we created for agy. Never touch another session.
    if os.path.isdir("/proc/self"):
        groups.clear()
        for entry in os.scandir("/proc"):
            if not entry.name.isdigit():
                continue
            try:
                with open(os.path.join(entry.path, "stat")) as f:
                    fields = f.read().rsplit(") ", 1)[1].split()
                if int(fields[3]) == child.pid and fields[0] != "Z":
                    groups.add(int(fields[2]))
            except (OSError, ValueError, IndexError):
                pass
    return groups


def _signal_group(child, sig):
    found = False
    for group in _groups(child):
        try:
            os.killpg(group, sig)
            found = True
        except ProcessLookupError:
            pass
    return found


def terminate(child):
    """Stop only the session created for this child, including descendants after leader exit."""
    with child._agy_group_lock:
        if child._agy_group_closed:
            return
        if sys.platform.startswith("linux") and child.poll() is None:
            # Let the subreaper finish its own tree, including new OS sessions.
            child.terminate()
            try:
                child.wait(timeout=4)
            except subprocess.TimeoutExpired:
                pass
        if _signal_group(child, signal.SIGTERM):
            until = time.monotonic() + _GRACE
            while time.monotonic() < until:
                if not _signal_group(child, 0):
                    break
                time.sleep(0.025)
            else:
                _signal_group(child, signal.SIGKILL)
        try:
            child.wait(timeout=3)
        except subprocess.TimeoutExpired:
            return  # watcher will finish cleanup when the leader actually exits
        child._agy_group_closed = True
        with _children_lock:
            _children.discard(child)


def _watch(child):
    # The output pipes may be inherited by a surviving MCP, so EOF is not a reliable
    # indicator of agy exit. Watch the leader independently of the readers.
    child.wait()
    terminate(child)


def spawn(argv, **kwargs):
    with _children_lock:
        if _stopping:
            raise RuntimeError("agy process manager is shutting down")
        command = ([sys.executable, os.path.join(os.path.dirname(__file__), "agy_guardian.py"), str(os.getpid()), *argv]
                   if sys.platform.startswith("linux") else argv)
        child = subprocess.Popen(command, start_new_session=True, **kwargs)
        child._agy_group_lock = threading.Lock()
        child._agy_group_closed = False
        _children.add(child)
    threading.Thread(target=_watch, args=(child,), daemon=True).start()
    return child


def run(argv, *, capture_output=False, timeout=None, **kwargs):
    """Like subprocess.run for agy, with cleanup on normal exit, failure and timeout."""
    if capture_output:
        kwargs.update(stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    child = spawn(argv, **kwargs)
    try:
        stdout, stderr = child.communicate(timeout=timeout)
        return subprocess.CompletedProcess(argv, child.returncode, stdout, stderr)
    finally:
        terminate(child)
        for pipe in (child.stdin, child.stdout, child.stderr):
            if pipe is not None:
                pipe.close()


def shutdown():
    """Stop only groups started by this process; reject new invocations during shutdown."""
    global _stopping
    with _children_lock:
        _stopping = True
        children = list(_children)
    for child in children:
        terminate(child)


atexit.register(shutdown)
