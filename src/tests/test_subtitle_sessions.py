import copy,tempfile,unittest
from pathlib import Path
from engine.audio_translation.sessions import SessionStore,APIError
from engine.context.subtitles.context import context_for
import test_streaming as stream

class HintPipeline(stream.StreamPipeline):
    def __init__(self):super().__init__();self.duration=6;self.hints=[]
    def prepare_chunk(self,job,start,end,report,check):
        self.hints.append(context_for(job,start,end,'en'))
        return super().prepare_chunk(job,start,end,report,check)

class SubtitleSessionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.video=self.root/'video.mp4';self.video.write_bytes(b'video');self.text=self.root/'one.srt'
        self.text.write_text('1\n00:00:01,000 --> 00:00:02,000\nCurrent clue.\n\n2\n00:00:03,000 --> 00:00:04,000\nFuture clue.\n',encoding='utf-8')
        self.pipeline=HintPipeline();self.store=SessionStore(self.root/'sessions',self.pipeline);self.addCleanup(self.store.close)
        self.source=self.store.subtitles.prepare(dict(video_path=str(self.video),source=dict(kind='file',path=str(self.text)),language='en',confirmed=True))
        self.selection=dict(mode='all',access='window',sources=[self.source['source_id']])

    def test_playback_carries_prepared_sources_into_windows_and_seek(self):
        payload=dict(client='lab',mode='playback',profile=dict(id='ru-single-voice-react',version='5'),source=dict(kind='file',path=str(self.video)),
            playback=dict(position_s=0,paused=True),subtitles=self.selection)
        state=self.store.create(payload);sid=state['session_id']
        stream.until(lambda:self.store.snapshot(sid)['stage']=='complete')
        self.assertEqual(self.pipeline.hints[0]['available'],2)
        self.store.playback(sid,dict(command_seq=1,action='seek',position_s=3))
        stream.until(lambda:len(self.pipeline.hints)==2)
        self.assertEqual(self.pipeline.hints[1]['cues'][0]['text'],'Future clue.')
        self.assertEqual(self.store.snapshot(sid)['subtitles']['sources'][0]['sha256'],self.source['sha256'])


if __name__=='__main__':unittest.main()
