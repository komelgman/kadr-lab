"""Packaged lab remains a thin, runnable HTTP application outside its working directory."""
import json,re,subprocess,sys,tempfile,time,unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request,build_opener,ProxyHandler
SOURCE=Path(__file__).resolve().parents[1]
class LabPackageTests(unittest.TestCase):
    def test_package_cli_serves_all_feature_assets_without_inference_packages(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);data=root/'data';log=root/'lab.log';session=None
            code="import sys,runpy;sys.path.insert(0,sys.argv.pop(1));runpy.run_module('lab',run_name='__main__')"
            command=[sys.executable,'-I','-S','-B','-X','utf8','-c',code,str(SOURCE),'--no-browser','--data-dir',str(data)]
            with log.open('wb') as output:
                child=subprocess.Popen(command,cwd=root,stdout=output,stderr=output)
                try:
                    for _ in range(100):
                        if (data/'session.json').exists():break
                        if child.poll() is not None:break
                        time.sleep(.03)
                    self.assertTrue((data/'session.json').exists(),log.read_text(encoding='utf-8',errors='replace'))
                    session=json.loads((data/'session.json').read_text(encoding='utf-8'));opener=build_opener(ProxyHandler({}))
                    def api(action):
                        req=Request(session['url']+'/api/'+action,data=b'{}',headers={'X-Kadr-Token':session['token'],'Content-Type':'application/json'})
                        with opener.open(req,timeout=3) as response:return json.load(response)
                    self.assertEqual(api('state')['app'],'kadr-lab');self.assertEqual(api('processing/state')['state'],'idle')
                    with opener.open(session['url'],timeout=3) as response:html=response.read().decode('utf-8')
                    assets=re.findall(r'(?:src|href)="(/[^"#]+\.(?:js|css))"',html)
                    self.assertGreaterEqual(len(assets),8)
                    for asset in assets:
                        with self.subTest(asset=asset),opener.open(session['url']+asset,timeout=3) as response:self.assertGreater(len(response.read()),20)
                    for path in ['/engine/server.py','/lab/application.py','/../engine-runtime.json']:
                        with self.subTest(path=path),self.assertRaises(HTTPError) as error:opener.open(session['url']+path,timeout=3)
                        self.assertIn(error.exception.code,(403,404));error.exception.close()
                    reused=subprocess.run(command,cwd=root,capture_output=True,timeout=4)
                    self.assertEqual(reused.returncode,0,reused.stderr.decode('utf-8',errors='replace'))
                    self.assertEqual(json.loads((data/'session.json').read_text(encoding='utf-8'))['pid'],session['pid'])
                    api('shutdown');child.wait(timeout=5);self.assertEqual(child.returncode,0)
                finally:
                    if child.poll() is None:child.terminate();child.wait(timeout=5)
