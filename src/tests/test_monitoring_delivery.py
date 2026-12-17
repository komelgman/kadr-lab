"""Check the monitoring files staged by the Windows installer."""
import importlib.util
from pathlib import Path
import tempfile
import unittest

from lab.features.history import monitoring

ROOT=Path(__file__).resolve().parents[2]
STAND=ROOT/"infra/observability"


def check_payload(case, folder):
    dest=folder/"infra/observability"
    expected={"compose.yaml","provider.yaml",*(f"dashboards/{k}.json" for k in monitoring.DASHBOARDS)}
    case.assertEqual(expected,{p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file()})
    case.assertEqual(monitoring.stand_folder(folder),dest)
    for file in expected:
        case.assertEqual((STAND/file).read_bytes(),(dest/file).read_bytes())


class DeliveryTests(unittest.TestCase):
    def test_inno_stage(self):
        spec=importlib.util.spec_from_file_location("build_setup",ROOT/"infra/setup/build.py")
        build=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(build)
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)/"Кадр Lab"
            folder.mkdir()
            build.stage(folder)
            check_payload(self, folder)
            self.assertIn("monitoring-start",(folder/"lab/web/index.html").read_text(encoding="utf8"))
