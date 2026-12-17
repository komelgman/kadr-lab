"""Exercise the loopback HTTP boundary with only the Docker command mocked."""
import http.client
import threading
import unittest
from unittest.mock import patch
from lab.features.history import local_lgtm as local


class LocalTests(unittest.TestCase):
    def request(self,port,path,origin=None,host=None,kind="application/json"):
        with local.Server(0,"container",["docker"]) as server:
            client=http.client.HTTPConnection(*server.server_address,timeout=3)
            self.assertEqual(server.server_address[0],"127.0.0.1")
            server.server_port=port
            thread=threading.Thread(target=server.handle_request,daemon=True)
            thread.start()
            headers={"Host":host or f"127.0.0.1:{port}","Content-Type":kind}
            if origin is not None:
                headers["Origin"]=origin
            try:
                client.request("POST",path,b"{}",headers)
                response=client.getresponse()
                return response.status,response.read()
            finally:
                client.close()
                thread.join(3)

    @patch.object(local.subprocess,"run")
    def test_refuse_before_exec(self,run):
        for port in (13000,14318):
            self.assertEqual(403,self.request(port,"/v1/logs",origin="https://example.invalid")[0])
            self.assertEqual(403,self.request(port,"/v1/logs",host="example.invalid")[0])
        self.assertEqual(403,self.request(14318,"/v1/traces",origin="http://127.0.0.1:14318")[0])
        self.assertEqual(404,self.request(14318,"/api/ds/query")[0])
        self.assertEqual(415,self.request(14318,"/v1/metrics",kind="text/plain")[0])
        run.assert_not_called()

    @patch.object(local.subprocess,"run")
    def test_fixed_destinations_and_response(self,run):
        run.return_value.stdout=b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n{}"
        for port,inner,path in [(13000,3000,"/api/ds/query"),(14318,4318,"/v1/traces")]:
            self.assertEqual((200,b"{}"),self.request(port,path))
            args=run.call_args.args[0]
            self.assertEqual(args[:5],["docker","exec","-i","container","/usr/bin/curl"])
            self.assertIn(f"http://127.0.0.1:{inner}"+path,args)
            self.assertEqual(run.call_args.kwargs["input"],b"{}")


class MonitoringLayoutTests(unittest.TestCase):
    def test_source_layout_without_installer_and_install_named_src(self):
        from pathlib import Path
        import tempfile
        from lab.features.history import monitoring

        def payload(root):
            folder = root / "infra/observability"
            (folder / "dashboards").mkdir(parents=True)
            for name in ["compose.yaml", "provider.yaml", *(f"dashboards/{k}.json" for k in monitoring.DASHBOARDS)]:
                (folder / name).touch()
            return folder

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            src = repo / "src"
            src.mkdir()
            (src / "requirements-control.txt").touch()
            (repo / "assets").mkdir()
            (repo / "assets/repository.txt").touch()
            source_payload = payload(repo)
            self.assertEqual(monitoring.stand_folder(src), source_payload)

            (src / "installation.json").touch()
            with self.assertRaisesRegex(ValueError, "комплект"):
                monitoring.stand_folder(src)
            (src / "installation.json").unlink()
            (src / "runtime").mkdir()
            with self.assertRaisesRegex(ValueError, "комплект"):
                monitoring.stand_folder(src)
            installed_payload = payload(src)
            self.assertEqual(monitoring.stand_folder(src), installed_payload)
