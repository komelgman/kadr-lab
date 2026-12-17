import ctypes,json,os,secrets,subprocess,sys,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
from engine.shared.ownership import ProcessGroup
from lab.adapters.engine import EngineClient


@unittest.skipUnless(os.name=="nt","Windows job ownership")
class OwnershipTests(unittest.TestCase):
    def test_closing_owner_kills_a_hung_service_and_its_child(self):
        group=ProcessGroup(secrets.token_hex(16))
        with tempfile.TemporaryDirectory() as temp:
            ready=Path(temp)/"ready.json"
            code=("from engine.shared.ownership import join_group; import subprocess,sys,time,json;"
                  "from pathlib import Path; join_group(sys.argv[1]);"
                  "child=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'],creationflags=0x08000000);"
                  "Path(sys.argv[2]).write_text(json.dumps({'pid':child.pid}));time.sleep(60)")
            service=subprocess.Popen([sys.executable,"-B","-c",code,group.name,str(ready)],
                cwd=Path(__file__).resolve().parents[1],creationflags=0x08000000)
            child_handle=None
            kernel=ctypes.WinDLL("kernel32",use_last_error=True)
            from ctypes import wintypes
            kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD];kernel.OpenProcess.restype=wintypes.HANDLE
            kernel.WaitForSingleObject.argtypes=[wintypes.HANDLE,wintypes.DWORD];kernel.WaitForSingleObject.restype=wintypes.DWORD
            kernel.CloseHandle.argtypes=[wintypes.HANDLE]
            try:
                for _ in range(100):
                    if ready.exists():break
                    if service.poll() is not None:self.fail("Test service exited before joining its job")
                    time.sleep(.03)
                self.assertTrue(ready.exists())
                child=json.loads(ready.read_text())["pid"]
                child_handle=kernel.OpenProcess(0x00100000,False,child)
                self.assertTrue(child_handle)
                group.close()
                service.wait(timeout=5)
                self.assertEqual(kernel.WaitForSingleObject(child_handle,5000),0)
            finally:
                group.terminate();group.close()
                if service.poll() is None:service.terminate();service.wait(timeout=5)
                if child_handle:kernel.CloseHandle(child_handle)

    def test_force_close_uses_owned_job_not_the_venv_launcher_pid(self):
        events=[]
        class Group:
            def terminate(self):events.append("terminate-tree")
            def close(self):events.append("close-owner")
        class Launcher:
            pid=111
            def wait(self,timeout):
                if not events:raise subprocess.TimeoutExpired("venv-launcher",timeout)
                return 0
            def terminate(self):self.fail("Must terminate the owned job, not merely the launcher")
        with tempfile.TemporaryDirectory() as tmp:
            client=EngineClient(Path(tmp)/"data",Path(tmp))
            client.group=Group();client.child=Launcher()
            client.close(wait_seconds=0)
        self.assertEqual(events,["terminate-tree","close-owner"])
