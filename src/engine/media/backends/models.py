"""Resident ASR/separation/TTS host, independent of the old application."""
import ctypes,os,subprocess,time
from pathlib import Path
import imageio_ffmpeg,numpy as np,soundfile as sf,torch
from faster_whisper import WhisperModel,BatchedInferencePipeline
from demucs_infer import DemucsSession
from engine.shared.audio import RATE
from engine.shared.model_paths import ollama_directory

FFMPEG=imageio_ffmpeg.get_ffmpeg_exe()

class LocalModels:
    def __init__(self,assets,report,check,directory):
        self.report,self.check=report,check;self.runtime_directory=Path(directory)
        self.runtime_directory.mkdir(parents=True,exist_ok=True)
        self.separator=self.generate=self.child=None
        self.references={};self.config=None;self.dll_handles=[]
        torch.set_num_threads(8)
        if os.name=='nt':
            cuda=ollama_directory()/'lib/ollama/cuda_v12'
            os.environ['PATH']=str(cuda)+';'+str(Path(torch.__file__).parent/'lib')+';'+os.environ['PATH']
            self.dll_handles.append(os.add_dll_directory(str(cuda)))
            self.dll_handles.extend(ctypes.WinDLL(str(cuda/name)) for name in ('cublasLt64_12.dll','cublas64_12.dll'))
        self.asr=WhisperModel(str(assets['asr']),device='cuda',compute_type='int8_float16',cpu_threads=8)
        self.recognizer=BatchedInferencePipeline(self.asr)
        from engine.media.recognition.reproducibility import SEPARATION_SHIFTS
        self.separator=DemucsSession(model='htdemucs',device='cuda',cache_dir=Path(assets['demucs']),shifts=SEPARATION_SHIFTS)
        self.separator.__enter__()
    def clear_session(self):
        self.config=None
        self.recognizer.last_speech_timestamp=0
        # Voice codes and their indices belong to the resident model, across media windows.
    def load_synthesis(self):
        if self.generate is None:raise ValueError('Synthesis must be initialized with the selected voice')
    def recognize(self,mono,hints):
        segments,info=self.recognizer.transcribe(mono,language=None,vad_filter=True,vad_parameters=dict(min_silence_duration_ms=250),word_timestamps=True,beam_size=3,batch_size=4,condition_on_previous_text=False)
        segments=list(segments);options=getattr(info,'transcription_options',None)
        self.vad_intervals=[dict(start=c['start']/16000,end=c['end']/16000) for c in getattr(options,'clip_timestamps',[]) if isinstance(c,dict)]
        return segments,info
    def ffmpeg(self,args):
        self.check()
        process=subprocess.Popen([FFMPEG,'-hide_banner','-loglevel','error','-nostdin',*map(str,args)],stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                                  creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        self.child=process
        try:
            while True:
                try: output,error=process.communicate(timeout=.2); break
                except subprocess.TimeoutExpired: self.check()
            self.check()
            if process.returncode:
                raise ValueError('Не удалось прочитать или обработать звук видео.')
            return output
        finally:
            if process.poll() is None: process.kill(); process.wait()
            self.child=None

    def read_source(self,before,after):
        scope=getattr(self,'access_scope',None)
        if scope is not None:scope.allow(before,after)
        from engine.media.torrserver import TorrentSource, read_window
        from engine.media.pcm import PCMSource
        if isinstance(self.source,PCMSource):
            return self.source.read(before,after)
        if isinstance(self.source,TorrentSource):
            return read_window(self.source,self.info['track']['index'],before,after,self.check)
        expected=round((after-before)*RATE)
        for attempt in range(3):
            self.check()
            try:
                args=['-ss',before,'-i',self.source,'-t',after-before,'-map',f'0:{self.info["track"]["index"]}',
                      '-vn','-sn','-ac','2','-ar',RATE,'-f','f32le','pipe:1']
                raw=self.ffmpeg(args)
                original=np.frombuffer(raw,dtype='<f4').reshape(-1,2).copy()
                if len(original)<expected-RATE*.5:raise ValueError('Видеопоток не вернул полный блок звука.')
                return np.pad(original,((0,max(0,expected-len(original))),(0,0)))[:expected]
            except ValueError:
                if attempt==2:raise
                self.report(phase='extract_retry',message=f'Повторяем чтение звука ({attempt+2}/3)')
                until=time.monotonic()+.5*(attempt+1)
                while time.monotonic()<until:
                    self.check()
                    time.sleep(.05)

    def synthesis(self,text,voice,controls,spans,*,observation=None):
        from engine.media.synthesis.attempts import synthesize
        self.load_synthesis()
        key=voice['reference_sha256']
        if key not in self.references: self.references[key]=self.generate.add_reference(voice['reference'])
        def generate(temperature,laci):
            try:
                with torch.inference_mode():
                    result=self.generate(text,voice['seed'],reference_index=self.references[key],temperature=temperature,laci=laci,controls=controls,control_spans=spans)
                result=np.asarray(result,dtype=np.float32).reshape(-1)
            except ValueError as exc:
                if 'zero-size array' not in str(exc):raise
                result=np.empty(0,dtype=np.float32)
            return result
        def retry():
            self.synthesis_retries=getattr(self,'synthesis_retries',0)+1
            self.report(phase='synthesis_retry',message='Повторяем озвучку короткой реплики')
        def valid(result):return result.size>=RATE*.1 and np.isfinite(result).all() and np.max(np.abs(result))>=.001
        return synthesize(generate,valid,self.check,retry,observation)

    def cancelled(self):
        try: self.check(); return False
        except InterruptedError: return True

    def fit_audio(self,wave,tempo,style):
        source=self.directory/'take.wav'
        sf.write(source,wave,RATE,subtype='FLOAT')
        # atempo needs lookahead even for tiny utterances. Flush with padding,
        # then trim the added silence back to the intended number of samples.
        factors=[f'apad=pad_dur={max(1.,tempo*.15):.6f}']
        remaining=tempo
        while remaining>2:factors.append('atempo=2');remaining/=2
        factors.append(f'atempo={remaining:.8f}')
        frames=max(1,round(len(wave)/tempo))
        factors.append(f'atrim=end_sample={frames}')
        factors.extend(f'equalizer=f={hz}:t=o:w=1:g={gain}' for hz,gain in zip(style['eq_hz'],style['eq_gain_db']))
        fitted=self.ffmpeg(['-i',source,'-af',','.join(factors),'-ar',RATE,'-ac','1','-f','f32le','pipe:1'])
        result=np.frombuffer(fitted,dtype='<f4').copy()
        if not result.size or not np.isfinite(result).all():raise ValueError('Не удалось подогнать длительность короткой реплики.')
        return result

    def close(self):
        if self.child and self.child.poll() is None:self.child.kill()
        if self.separator:self.separator.__exit__(None,None,None)
        self.dll_handles.clear()
