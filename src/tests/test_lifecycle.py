import sys,types,unittest
from pathlib import Path
from unittest.mock import patch
from engine.media.backends.runtime import ModelRuntime


class PipelineLifecycleTests(unittest.TestCase):
    def test_failed_model_loading_releases_mutex_on_the_worker_thread(self):
        pipeline=ModelRuntime(Path.cwd().parent)
        calls=[]
        class Kernel:
            def ReleaseMutex(self,handle):calls.append(("release",handle))
            def CloseHandle(self,handle):calls.append(("close",handle))
        def acquire():
            pipeline.gpu_handle=123;pipeline.kernel=Kernel()
        class Engine:
            def __init__(self,*args,**kwargs):raise ValueError("Missing model weights")
        with patch.object(pipeline,"acquire_gpu",side_effect=acquire),patch.dict(sys.modules,{"engine.media.backends.models":types.SimpleNamespace(LocalModels=Engine)}),patch.object(sys,"path",sys.path.copy()):
            with self.assertRaises(ValueError):
                pipeline.ensure(dict(directory=Path.cwd()),lambda *args,**kwargs:None,lambda:None)
        self.assertIsNone(pipeline.gpu_handle)
        self.assertEqual(calls,[("release",123),("close",123)])
