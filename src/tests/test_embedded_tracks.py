"""Confirm actual mux, demux, attribution, consent and time scope without user media."""
import subprocess
import tempfile
import unittest
from pathlib import Path


def fixture(folder):
    from imageio_ffmpeg import get_ffmpeg_exe
    folder=Path(folder)
    source=folder/'raw.ass'
    source.write_text("""[Script Info]
ScriptType: v4.00+
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.25,0:00:01.50,Default,Max,0,0,0,,Wyszłam.
""",encoding='utf8')
    video=folder/'clip.mkv'
    subprocess.run([get_ffmpeg_exe(),'-v','error','-nostdin','-f','lavfi','-i','anullsrc=d=2',
                    '-i',str(source),'-map','0:a','-map','1:s','-c:a','pcm_s16le','-c:s','copy',
                    '-metadata:s:s:0','language=pol',str(video)],check=True,timeout=10)
    return video


class EmbeddedTracks(unittest.TestCase):
    def test_real_track_and_external_file_are_separate_hints(self):
        from engine.pipeline import LocalPipeline
        from engine.audio_translation.sessions import SessionStore
        from engine.context.subtitles.context import context_for
        from engine.context.subtitles.service import bind_job
        with tempfile.TemporaryDirectory() as directory:
            folder=Path(directory)
            video=fixture(folder)
            video.with_suffix('.en.srt').write_text('1\n00:00:00,250 --> 00:00:01,500\nHello!\n')
            pipeline=LocalPipeline(folder)
            store=SessionStore(folder/'sessions',pipeline)
            try:
                client=store.subtitles
                result=client.nearby(dict(video_path=str(video)))
                self.assertEqual(len(result['items']),2,result)
                item,=[x for x in result['items'] if 'stream_index' in x]
                self.assertEqual((item['stream_index'],item['language']),(1,'pl'))
                self.assertNotEqual(client.worker.pid,pipeline.media.worker.pid)
                self.assertFalse(pipeline.media.ready)
                self.assertEqual(list((folder/'subtitles').glob('*.json')),[])
                payload=dict(video_path=str(video),source=dict(kind='embedded',stream_index=1),confirmed=True)
                for bad in (dict(confirmed=False),dict(confirmed=1),dict(language='en'),
                            dict(source=dict(kind='embedded',stream_index=0))):
                    with self.assertRaises(ValueError):client.prepare(dict(payload,**bad))
                self.assertEqual(list((folder/'subtitles').glob('*.json')),[])
                source=client.prepare(payload)
                self.assertEqual((source['provider'],source['labelled_cues']),('embedded',1))
                job=dict(view={},range=dict(from_s=0.,to_s=2.))
                bind_job(job,client,dict(mode='all',access='window',sources=[source['source_id']]),video)
                cue,=context_for(job,0,2,'en')['cues']
                self.assertEqual((cue['start_s'],cue['end_s'],cue['annotations']['speaker'],cue['text']),
                                 (.25,1.5,'Max','Wyszłam.'))
                job['range']['to_s']=1.
                self.assertFalse(context_for(job,0,2,'en')['cues'])
            finally:
                store.close()
            self.assertIsNone(pipeline.media.worker.pid)
            self.assertIsNone(client.worker.pid)
