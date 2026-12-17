"""Subtitle text is source-bound input, with a separate immutable time capability."""
import copy
from pathlib import Path
import tempfile
import unittest

from engine.context.subtitles.text import parse
from engine.context.subtitles.service import SubtitleService
from engine.context.subtitles.context import context_for
from engine.audio_translation.experiments.access import AudioAccess

SRT='1\n00:00:01,000 --> 00:00:03,000\nHello <i>Dad</i>.\n\n2\n00:00:03,000 --> 00:00:06,000\nFuture reply.\n'

class SubtitleTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.video=self.root/'video.mp4';self.video.write_bytes(b'video')
        self.text=self.root/'episode.en.srt';self.text.write_text(SRT,encoding='utf-8')
        self.service=SubtitleService(self.root/'subtitles')

    def prepare(self,language='en',**extra):
        return self.service.prepare(dict(video_path=str(self.video),source=dict(kind='file',path=str(self.text)),
            language=language,confirmed=True,**extra))

    def job(self,mode='all',access='window',sources=None):
        selection=dict(mode=mode,access=access,sources=sources or [self.prepare()['source_id']])
        return dict(subtitle_options=selection,subtitle_sources=self.service.bind(selection,self.video),
            range=dict(from_s=0,to_s=6),access_scope=AudioAccess(0,3),context=dict(language='en'))

    def test_parses_srt_vtt_and_rejects_invalid_or_excessive_text(self):
        self.assertEqual(parse(SRT.encode(),'.srt')[0].text,'Hello Dad.')
        self.assertEqual(parse(b'WEBVTT\n\n00:01.000 --> 00:03.000 align:start\nhello\n','.vtt')[0].end_s,3)
        for value in [b'not subtitles',b'1\n00:00:03,000 --> 00:00:01,000\nbad',b'1\n00:00:01,000 --> 00:00:02,000\n'+b'x'*2001]:
            with self.subTest(value=value[:20]),self.assertRaises(ValueError):parse(value,'.srt')

    def test_preparation_is_immutable_and_survives_service_restart(self):
        prepared=self.prepare();self.text.write_text(SRT.replace('Hello','Changed'),encoding='utf-8')
        resumed=SubtitleService(self.root/'subtitles')
        selection=dict(mode='all',access='full',sources=[prepared['source_id']])
        bound=resumed.bind(selection,self.video)
        self.assertEqual(bound[0].cues[0].text,'Hello Dad.')
        self.assertEqual(prepared['sha256'],bound[0].sha256)
        self.assertNotIn('path',prepared)

    def test_wrong_or_changed_video_and_missing_confirmation_are_rejected(self):
        prepared=self.prepare();other=self.root/'other.mp4';other.write_bytes(b'other')
        selection=dict(mode='all',access='full',sources=[prepared['source_id']])
        with self.assertRaises(ValueError):self.service.bind(selection,other)
        self.video.write_bytes(b'video changed')
        with self.assertRaises(ValueError):self.service.bind(selection,self.video)
        with self.assertRaises(ValueError):self.service.prepare(dict(video_path=str(self.video),source=dict(kind='file',path=str(self.text)),language='en',confirmed=False))

    def test_window_requires_whole_cue_and_full_text_does_not_expand_audio(self):
        job=self.job();before=copy.deepcopy(job['access_scope'])
        cues=context_for(job,0,6,'en')['cues']
        self.assertEqual([c['text'] for c in cues],['Hello Dad.'])
        job['subtitle_options']['access']='full'
        self.assertEqual(len(context_for(job,0,6,'en')['cues']),2)
        self.assertEqual(job['access_scope'],before)
        with self.assertRaises(ValueError):job['access_scope'].allow(3,6)

    def test_offset_language_modes_and_disabled_selection(self):
        source=self.prepare(offset_s=1)['source_id'];ru=self.prepare(language='ru')['source_id'];es=self.prepare(language='es')['source_id']
        job=self.job(access='full',sources=[source,ru,es]);job['subtitle_options']['mode']='original'
        self.assertEqual({c['language'] for c in context_for(job,0,7,'en')['cues']},{'en'})
        self.assertEqual(context_for(job,0,7,'en')['cues'][0]['start_s'],2)
        job['subtitle_options']['mode']='original_target'
        self.assertEqual({c['language'] for c in context_for(job,0,7,'en')['cues']},{'en','ru'})
        job['subtitle_options']['mode']='all'
        self.assertEqual({c['language'] for c in context_for(job,0,7,'en')['cues']},{'en','ru','es'})
        job['subtitle_options']['mode']='none'
        self.assertEqual(context_for(job,0,7,'en')['cues'],[])

    def test_cache_tampering_and_arbitrary_source_ids_are_rejected(self):
        prepared=self.prepare();path=self.root/'subtitles'/(prepared['source_id']+'.json')
        path.write_text(path.read_text(encoding='utf-8').replace('Hello Dad.','Forged text'),encoding='utf-8')
        for source in [prepared['source_id'],'../outside']:
            with self.subTest(source=source),self.assertRaises(ValueError):
                SubtitleService(self.root/'subtitles').bind(dict(mode='all',access='full',sources=[source]),self.video)

    def test_no_matching_interval_is_an_explicit_empty_result(self):
        result=context_for(self.job(),20,25,'en')
        self.assertEqual(result['cues'],[]);self.assertEqual(result['available'],0)

if __name__=='__main__':unittest.main()
