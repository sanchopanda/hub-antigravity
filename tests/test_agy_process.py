"""Test process ownership with real harmless child processes, without agy or MCP."""
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import agy_process

CHILD = "import os,signal,time; signal.signal(signal.SIGTERM,signal.SIG_IGN); print(os.getpid(),flush=True); time.sleep(60)"
PARENT = """
import subprocess,sys,time
p=subprocess.Popen([sys.executable,'-c',sys.argv[1]],stdout=subprocess.PIPE,text=True, **({"process_group":0} if sys.argv[3]=="group" else {"start_new_session":True} if sys.argv[3]=="session" else {}))
pid=p.stdout.readline().strip()
with open(sys.argv[2],'w') as f: f.write(pid)
if sys.argv[3]=='wait': time.sleep(60)
"""


def running(pid):
    try:
        result=subprocess.run(['ps','-o','stat=','-p',str(pid)],capture_output=True,text=True,timeout=3)
        return bool(result.stdout.strip()) and not result.stdout.strip().startswith('Z')
    except OSError:
        return False


class ProcessGroup(unittest.TestCase):
    def gone(self, pid):
        until=time.monotonic()+4
        while running(pid) and time.monotonic()<until:
            time.sleep(.05)
        self.assertFalse(running(pid), f'child {pid} survived')

    def test_repeated_success_cleans_descendants(self):
        with tempfile.TemporaryDirectory() as tmp:
            for i in range(3):
                marker=Path(tmp)/str(i)
                got=agy_process.run([sys.executable,'-c',PARENT,CHILD,str(marker),'exit'],capture_output=True,text=True,timeout=5)
                self.assertEqual(got.returncode,0)
                self.gone(int(marker.read_text()))

    def test_timeout_cleans_descendants_and_preserves_other_group(self):
        other=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'],start_new_session=True)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                marker=Path(tmp)/'pid'
                with self.assertRaises(subprocess.TimeoutExpired):
                    agy_process.run([sys.executable,'-c',PARENT,CHILD,str(marker),'wait'],capture_output=True,text=True,timeout=1)
                self.gone(int(marker.read_text()))
                self.assertIsNone(other.poll())
        finally:
            other.terminate(); other.wait(timeout=3)

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux session-wide cleanup")
    def test_child_in_own_process_group_is_cleaned(self):
        with tempfile.TemporaryDirectory() as tmp:
            marker=Path(tmp)/'pid'
            child=agy_process.spawn([sys.executable,'-c',PARENT,CHILD,str(marker),'group'])
            self.assertEqual(child.wait(timeout=4),0)
            self.gone(int(marker.read_text()))
            agy_process.terminate(child)

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux subreaper")
    def test_detached_session_is_cleaned(self):
        with tempfile.TemporaryDirectory() as tmp:
            marker=Path(tmp)/'pid'
            child=agy_process.spawn([sys.executable,'-c',PARENT,CHILD,str(marker),'session'])
            self.assertEqual(child.wait(timeout=5),0)
            self.gone(int(marker.read_text()))

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux stdio supervisor")
    def test_stdio_reconnect_eof_stops_old_children(self):
        with tempfile.TemporaryDirectory() as tmp:
            for i in range(2):
                marker=Path(tmp)/str(i)
                cmd = [sys.executable, str(Path(__file__).resolve().parents[1]/"agy_guardian.py"), "--stdio",
                       sys.executable, '-c', PARENT, CHILD, str(marker), 'wait']
                proc=subprocess.Popen(cmd,stdin=subprocess.PIPE)
                try:
                    until=time.monotonic()+4
                    while not marker.exists() and time.monotonic()<until:
                        time.sleep(.025)
                    self.assertTrue(marker.exists())
                    proc.stdin.close()
                    proc.wait(timeout=5)
                    self.gone(int(marker.read_text()))
                finally:
                    if proc.poll() is None: proc.terminate();proc.wait(timeout=5)

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux parent-death supervision")
    def test_parent_crash_stops_detached_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            marker=Path(tmp)/'pid'
            code=("import agy_process,sys,time; "
                  "agy_process.spawn([sys.executable,'-c',sys.argv[1],sys.argv[2],sys.argv[3],'wait']); "
                  "time.sleep(60)")
            owner=subprocess.Popen([sys.executable,'-c',code,PARENT,CHILD,str(marker)],cwd=str(Path(__file__).resolve().parents[1]))
            try:
                until=time.monotonic()+4
                while not marker.exists() and time.monotonic()<until:
                    time.sleep(.025)
                self.assertTrue(marker.exists())
                owner.kill();owner.wait(timeout=3)
                self.gone(int(marker.read_text()))
            finally:
                if owner.poll() is None: owner.kill();owner.wait(timeout=3)

    def test_supervisor_shutdown_stops_active_child_group(self):
        with tempfile.TemporaryDirectory() as tmp:
            marker=Path(tmp)/'pid'
            code = ("import agy_process,signal,sys,time; "
                    "signal.signal(signal.SIGTERM,lambda *_: (agy_process.shutdown(),sys.exit(0))); "
                    "agy_process.spawn([sys.executable,'-c',sys.argv[1],sys.argv[2],sys.argv[3],'wait']); "
                    "time.sleep(60)")
            supervisor=subprocess.Popen([sys.executable,'-c',code,PARENT,CHILD,str(marker)],cwd=str(Path(__file__).resolve().parents[1]))
            try:
                until=time.monotonic()+4
                while not marker.exists() and time.monotonic()<until:
                    time.sleep(.025)
                self.assertTrue(marker.exists())
                supervisor.terminate()
                self.assertEqual(supervisor.wait(timeout=5),0)
                self.gone(int(marker.read_text()))
            finally:
                if supervisor.poll() is None: supervisor.terminate(); supervisor.wait(timeout=5)

    def test_streaming_process_cleans_after_natural_exit(self):
        with tempfile.TemporaryDirectory() as tmp:
            marker=Path(tmp)/'pid'
            child=agy_process.spawn([sys.executable,'-c',PARENT,CHILD,str(marker),'exit'])
            self.assertEqual(child.wait(timeout=4),0)
            self.gone(int(marker.read_text()))
            agy_process.terminate(child)

if __name__ == '__main__':
    unittest.main()
