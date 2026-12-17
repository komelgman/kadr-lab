"""Start the local dashboard stack without starting a translation or exporting a session."""
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock,patch
from lab.features.history.commands import dispatch
from lab.features.history import monitoring as m

ROOT=Path(__file__).resolve().parents[1]


class MonitoringTests(unittest.TestCase):
    def setUp(self):
        self.engine=Mock(root=ROOT)
        self.image=(ROOT.parent/"infra/observability/compose.yaml").read_bytes().split(b"image: ")[1].split()[0]

    def start(self):
        return dispatch(self.engine,"history/monitoring/start",{})

    def test_existing_stack_is_reused_without_docker_or_history(self):
        with patch.object(m,"ready",return_value=True),patch.object(m,"run") as command:
            self.assertEqual(self.start(),{"status":"ready","started":False})
            command.assert_not_called()
        self.assertFalse(self.engine.method_calls)

    def test_no_client_options_or_concurrent_launch(self):
        for args in ({"path":"remote"},{"session_id":"x"},{"context":"ssh://host"}):
            with self.assertRaises(ValueError):
                dispatch(self.engine,"history/monitoring/start",args)
        with m.START_LOCK,self.assertRaisesRegex(ValueError,"уже"):
            self.start()

    def test_missing_files_and_engine_are_actionable(self):
        with patch.object(m,"ready",return_value=False),patch.object(m,"candidates",return_value=[]):
            with self.assertRaisesRegex(ValueError,"Docker"):
                self.start()
            with tempfile.TemporaryDirectory() as tmp:
                self.engine.root=Path(tmp)
                with self.assertRaisesRegex(ValueError,"комплект"):
                    self.start()

    def test_native_then_wsl_fixed_arguments_no_history_and_wait_for_readiness(self):
        commands=[]
        def run(cmd,folder,timeout):
            commands.append(cmd)
            self.assertEqual(folder,ROOT.parent/"infra/observability")
            if "inspect" in cmd:
                return subprocess.CompletedProcess(cmd,0,b"a"*64+b" none "+self.image,b"")
            if cmd[0]=="docker.exe":
                raise OSError()
            return subprocess.CompletedProcess(cmd,0,b"29.0.0" if "version" in cmd else b"linux",b"")
        with patch.object(m,"candidates",return_value=[(["docker.exe"],False),(["wsl.exe","--exec","docker"],True)]), \
             patch.object(m,"ready",side_effect=[False,False,True]),patch.object(m,"run",side_effect=run), \
             patch.object(m,"connect_local") as keep,patch.object(m.time,"sleep"):
            self.assertTrue(self.start()["started"])
            keep.assert_called_once()
        self.assertIn("--no-recreate",commands[-1])
        self.assertIn("--wait",commands[-1])
        self.assertIn("compose.yaml",commands[-1])
        self.assertNotIn("down",commands[-1])
        self.assertFalse(self.engine.method_calls)

    def test_command_failures_do_not_disclose_diagnostics(self):
        for error in (subprocess.CompletedProcess([],1,b"",b"port is already allocated SECRET"),
                      subprocess.TimeoutExpired(["SECRET"],1)):
            def run(cmd,*args):
                if "inspect" in cmd:
                    return subprocess.CompletedProcess(cmd,0,b"a"*64+b" none "+self.image,b"")
                if "up" not in cmd:
                    return subprocess.CompletedProcess(cmd,0,b"29.0.0" if "version" in cmd else b"linux",b"")
                if isinstance(error,Exception):
                    raise error
                return error
            with patch.object(m,"ready",return_value=False),patch.object(m,"candidates",return_value=[(["docker"],False)]), \
                 patch.object(m,"run",side_effect=run),self.assertRaises(ValueError) as caught:
                self.start()
            self.assertNotIn("SECRET",str(caught.exception))

    def test_declines_unavailable_and_legacy_dashboard_receivers(self):
        with patch.object(m,"probe",return_value=(200,b"not-the-local-gateway")):
            self.assertFalse(m.ready())

    def test_dashboard_without_receiver_is_not_ready(self):
        def probe(port,path):
            if path=="/kadr/ready":
                return 200,b"kadr-local-v2"
            if path.startswith("/api/dashboards/uid/"):
                import json
                return 200,json.dumps({"dashboard":{"uid":path.split("/")[-1]}}).encode()
            return 502,b""
        with patch.object(m,"probe",side_effect=probe):
            self.assertFalse(m.ready())

    def test_isolation_and_digest_in_payload(self):
        config=(ROOT.parent/"infra/observability/compose.yaml").read_text(encoding="utf8")
        self.assertIn("network_mode: none",config)
        self.assertNotIn("ports:",config)
        self.assertNotIn("gateway:",config)
        self.assertEqual(config.count("@sha256:"),1)
        self.assertEqual(config.count("no-new-privileges:true"),1)
        self.assertNotIn("docker.sock",config)

    def test_check_version_and_desktop_location_without_system_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe=Path(tmp)/"Docker/Docker/resources/bin/docker.exe"
            exe.parent.mkdir(parents=True)
            exe.touch()
            with patch.dict(m.os.environ,{"ProgramFiles":tmp}),patch.object(m.shutil,"which",return_value=None):
                self.assertEqual(m.docker_cli(),str(exe))
        self.assertFalse(m.supported(b"2.19.9",20))
        self.assertTrue(m.supported(b"v2.20.0-desktop.2",20))
        self.assertTrue(m.supported(b"5.7.0",20))

    def test_incompatible_stopped_instance_never_starts(self):
        for config in (b" bridge "+self.image,b" none stale"):
            commands=[]
            def run(cmd,folder,timeout):
                commands.append(cmd)
                data=b"a"*64+config if "inspect" in cmd else b"29.0.0" if "version" in cmd else b"linux"
                return subprocess.CompletedProcess(cmd,0,data,b"")
            with patch.object(m,"candidates",return_value=[(["docker"],False)]), \
                 patch.object(m,"run",side_effect=run),patch.object(m,"ready",return_value=False),self.assertRaises(ValueError):
                self.start()
            self.assertFalse(any("up" in cmd or "start" in cmd for cmd in commands))

    def test_rejects_networked_container(self):
        with patch.object(m,"run",return_value=Mock(returncode=0,stdout=b"a"*64+b" bridge")), \
             patch.object(m.subprocess,"Popen") as popen:
            with self.assertRaisesRegex(ValueError,"изоляц"):
                m.connect_local(["docker"], ROOT)
            popen.assert_not_called()

    def test_windows_candidates_stay_local(self):
        with patch.object(m.shutil,"which",side_effect=lambda name:name), \
             patch.object(m,"distributions",side_effect=[["Debian"],["Debian","Ubuntu","lab-docker","docker-desktop"]]):
            choices=list(m.candidates())
        self.assertIn("npipe:////./pipe/docker_engine",choices[0][0])
        self.assertEqual([x[0][2] for x in choices[1:]],["Debian","lab-docker"])
        for cmd,wsl in choices[1:]:
            self.assertTrue(wsl)
            self.assertIn("unix:///var/run/docker.sock",cmd)
