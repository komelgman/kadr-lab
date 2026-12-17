"""Resident model lifetime and explicit external asset locations."""
import ctypes,os,sys,time,tempfile
from pathlib import Path

from engine.media.config import MediaConfig

class ModelRuntime(MediaConfig):
    def __init__(self, *args, **options):
        super().__init__(*args, **options)
        self.engine = self.source_analyzer = self.source_analysis_error = self.gpu_handle = None
        self.check = lambda: None
        self.report = lambda *args, **values: None

    def execution_environment(self):
        import platform
        from engine.media.backends.models import torch
        return dict(python=platform.python_version(),system=platform.system(),
                    accelerator=torch.cuda.get_device_name(0),total_memory_bytes=torch.cuda.get_device_properties(0).total_memory,
                    torch=torch.__version__,weight_hashes='unavailable')

    def describe(self,source):
        import av
        from engine.media.torrserver import open_container
        with open_container(source,self.check) as media:
            duration=media.duration/av.time_base if media.duration else max(
                (float(t.duration*t.time_base) for t in media.streams if t.duration),default=0)
            tracks=[dict(index=t.index,language=t.metadata.get('language','und'),title=t.metadata.get('title','')) for t in media.streams.audio]
        if not tracks:raise ValueError('В видео нет аудиодорожки.')
        track=next((t for t in tracks if t['language'] not in ('ru','rus','und')),tracks[0])
        return dict(duration=duration,tracks=tracks,track=track)

    def prepare_audio(self, job, report, check):
        from engine.shared.instrumentation import observe
        self.ensure(job,report,check)
        if self.source_analyzer is None and self.source_analysis_error is None:
            from engine.media.recognition.analysis import SourceAnalyzer
            from engine.media.recognition.acoustic import acoustic_profile
            from engine.media.recognition.diarization import profile as diarization_profile
            try:
                with observe(job,'runtime.load_source_analysis','recognition',parameters=dict(**acoustic_profile(),**diarization_profile())):
                    report('Загружаем модели исходных говорящих…')
                    analyzer=SourceAnalyzer(self.assets['source_analysis'],self.assets.get('diarization'))
                    analyzer.load()
                    self.source_analyzer=analyzer
                    check()
            except InterruptedError:raise
            except (OSError,ValueError,RuntimeError,ImportError) as error:
                check();self.source_analysis_error=type(error).__name__

    def recognize(self, job, report, check):
        from engine.media.recognition.service import run
        return run(self,job,report,check)

    def synthesize(self, job, utterance_id, report, check):
        from engine.media.synthesis.service import run
        return run(self,job,utterance_id,report,check)

    def mix(self, job, report, check):
        from engine.media.mixing.service import run
        return run(self,job,report,check)

    def ensure(self, job, report, check):
        self.check,self.report = check,report
        check()
        if self.engine is not None:
            self.engine.access_scope=job.get('access_scope')
            return self.engine
        self.acquire_gpu()
        try:
            report("Загружаем модели подготовки звука и распознавания…")
            from engine.media.backends.gpu_environment import configure_triton
            configure_triton()
            os.environ['HF_HOME']=str(self.components/'cache/huggingface')
            os.environ['HF_HUB_DISABLE_TELEMETRY']='1'
            cache=Path(tempfile.gettempdir())/'kadr-engine-cache'
            os.environ['TORCHINDUCTOR_CACHE_DIR']=str(cache/'torch')
            os.environ['TRITON_CACHE_DIR']=str(cache/'triton')
            os.environ['PYTORCH_CUDA_ALLOC_CONF']='backend:native'
            os.environ['ZONOS3_TTS_NORM']='0'
            from engine.media.backends.models import LocalModels as Engine
            from engine.shared.instrumentation import observe
            with observe(job,'runtime.load_audio_models','recognition'):
                self.engine = Engine(self.assets,lambda **values:self.report(values.get("message","Обработка…")),
                                     lambda:self.check(),directory=self.runtime_directory or job["directory"]/"runtime")
        except BaseException:
            self.release_gpu()
            raise
        check()
        self.engine.access_scope=job.get('access_scope')
        return self.engine

    def acquire_gpu(self):
        if self.gpu_handle is not None: return
        if os.name != "nt": return
        from ctypes import wintypes
        kernel=ctypes.WinDLL("kernel32",use_last_error=True)
        kernel.CreateMutexW.argtypes=[ctypes.c_void_p,wintypes.BOOL,wintypes.LPCWSTR]
        kernel.CreateMutexW.restype=wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes=[wintypes.HANDLE,wintypes.DWORD]
        kernel.WaitForSingleObject.restype=wintypes.DWORD
        kernel.ReleaseMutex.argtypes=[wintypes.HANDLE]
        kernel.CloseHandle.argtypes=[wintypes.HANDLE]
        handle=kernel.CreateMutexW(None,False,"Local\\KadrZonosGPU")
        if not handle: raise ValueError("Не удалось получить доступ к GPU.")
        began=time.monotonic()
        while True:
            result=kernel.WaitForSingleObject(handle,100)
            if result in (0,0x80):
                self.gpu_handle,self.kernel=handle,kernel
                return
            try:
                self.check()
                if result != 0x102: raise ValueError("Не удалось дождаться GPU.")
                self.report("GPU занят озвучкой другого просмотра. Ожидаем освобождения…")
                if time.monotonic()-began>15:
                    raise ValueError("GPU занят другим просмотром «Кадра». Переключите тот просмотр на оригинал и повторите.")
            except BaseException:
                kernel.CloseHandle(handle)
                raise

    def release_gpu(self):
        if self.gpu_handle is not None:
            self.kernel.ReleaseMutex(self.gpu_handle)
            self.kernel.CloseHandle(self.gpu_handle)
            self.gpu_handle=None

    def close(self):
        try:
            if self.engine: self.engine.close()
        finally:
            self.engine=None
            if self.source_analyzer is not None:self.source_analyzer.close()
            self.source_analyzer=None;self.source_analysis_error=None
            self.synthesis_warmed=False
            self.semantic_costs=None
            self.release_gpu()
