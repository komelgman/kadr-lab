"""Small multilingual fixtures. No network, media, or language model."""
import unittest
from types import SimpleNamespace as S
from tests.support_cycle import setup


def cue(code,text,suffix='0',start=0.,end=1.):
    return dict(source_id=f'sub-{code}:{suffix}',text=text,start_s=start,end_s=end,language=code)


class MultilingualTests(unittest.TestCase):
    def test_adjacent_subtitles_belong_to_the_open_video_and_owner(self):
        from lab.features.subtitles.service import Subtitles
        from engine.shared.source_identity import signature
        from pathlib import Path
        import tempfile,threading
        with tempfile.TemporaryDirectory() as folder:
            video=Path(folder)/'Series.S01E02.mp4';video.write_bytes(b'v')
            for name in ('Series.S01E02.pol.srt','Series.S01E02.en.vtt','Series.S01E02.ru.srt',
                         'Series.S01E03.en.srt','Series.S01E02.xx.srt','Series.S01E02.es.exe'):
                (video.parent/name).write_bytes(b'test')
            job=dict(view=dict(id='job',owner='user'),cancelled=threading.Event(),source=video,file_signature=signature(video))
            from engine.context.subtitles.service import SubtitleService
            service=SubtitleService(Path(folder)/'cache')
            engine=S(subtitle_request=lambda action,payload:getattr(service,action)(payload))
            lab=Subtitles(S(lock=threading.Lock(),job=job),engine)
            with self.assertRaises(ValueError):lab.dispatch('subtitles/nearby',dict(job='job',owner='stranger'))
            found=lab.dispatch('subtitles/nearby',dict(job='job',owner='user'))
            self.assertCountEqual([s['language'] for s in found['items']],['ru','en','pl'])
            video.write_bytes(b'changed')
            with self.assertRaises(ValueError):lab.dispatch('subtitles/nearby',dict(job='job',owner='user'))

    def test_search_profiles_bound_complementary_languages(self):
        from engine.context.subtitles.multilingual import search_languages
        from engine.context.subtitles.catalogs import NAMES
        self.assertEqual(search_languages('kor'),['ko','ru','en','pl'])
        self.assertEqual(search_languages('en'),['en','ru','pl','es'])
        for code in [*NAMES,'und','jp','zh','ru']:
            codes=search_languages(code)
            self.assertIn('ru',codes)
            self.assertLessEqual(len(codes),4)
            self.assertEqual(len(set(codes)),len(codes))
            self.assertTrue(set(codes)<=set(NAMES))

    def test_catalog_surrenders_room_to_scarce_languages(self):
        from engine.context.subtitles.catalogs import Catalogs
        catalog=Catalogs(allowed=['gestdown'])
        def fake(q,t):
            return [dict(language=i,remote_id=str(n)) for n,i in enumerate(['en']*90+['pl','es'])]
        catalog.gestdown=fake
        result=catalog.search(dict(catalog='gestdown',title='Example',languages=['en','pl','es']))
        self.assertEqual(len(result['items']),80)
        self.assertEqual([r['language'] for r in result['items'][:3]],['en','pl','es'])

    def test_rank_signals_across_tracks_without_future_or_duplicate_dialogue(self):
        from engine.context.subtitles.context import select_captions
        target=dict(text='I left.',start_s=0.,end_s=1.)
        rows=[cue('en','I left.',i) for i in range(17)]+[cue('pl','Wyszłam.'),cue('ru','Я ушла.'),cue('de','Sie?',start=2.,end=3.)]
        selected=select_captions(dict(mode='all',cues=rows,available=len(rows)),target,original='en')
        self.assertCountEqual([x['language'] for x in selected['cues']],['en','pl','ru'])
        self.assertEqual(selected['omitted'],17)

    def test_focus_prefers_informative_translation_and_keeps_reply(self):
        from evals.suites.dialogue_probes import focus_sources,conflict
        c,_,_=setup(text='I left.')
        c.data['subtitles']=[cue('eng','I left.'),cue('de','Ich ging.'),cue('pl','Wyszłam.')]
        self.assertEqual(focus_sources(c.data,None)[0]['language'],'pl')
        self.assertFalse(conflict(c.data))
        reply=dict(source_id='next',text='Yes.',start_s=1.,end_s=2.)
        c.data['observations']=[reply]
        self.assertEqual(focus_sources(c.data,reply),[reply])
        c.data['subtitles']=[cue('pl','Wyszłam.',end=7.),cue('es','[música]')]
        self.assertFalse(focus_sources(c.data,None))

    def test_translated_gender_stays_local_and_is_visible_on_the_wire(self):
        from engine.context.subtitles.prompt import pack
        from engine.audio_translation.translation.results import remember_source
        from engine.audio_translation.history.store import archive_reasoning
        c,m,_=setup(text='I left.')
        c.job['react_v5']={}
        c.data['subtitles']=[cue('pl','Wyszłam.')]
        result=c.advance()
        self.assertNotIn('speaker_gender',result['facts'])
        self.assertIn('польский — "Wyszłam."',m.calls[-1]['system'])
        self.assertNotIn('Признаки голосов по звуку',m.calls[-1]['system'])
        self.assertEqual(m.calls[-1]['data'],'I left.')

        memory={};remember_source(memory,dict(result,target=c.data['target']))
        self.assertNotIn('_voice_fact',memory['u1'])
        steps=archive_reasoning(dict(steps=result['events']))['steps']
        for action in ('translate',):
            self.assertEqual(next(s for s in steps if s['action']==action)['subtitle_languages'],['pl'])
        self.assertNotIn('Wyszłam',str(steps))

    def test_conflicting_cues_and_ambiguous_alignment_cannot_assign_a_voice(self):
        from engine.context.subtitles.multilingual import role_clues
        c,_,_=setup(text='I left.')
        c.data['subtitles']=[cue('pl','Wyszłam.'),cue('ru','Я ушёл.')]
        self.assertNotIn('speaker_gender',role_clues(c.data))
        c.data['subtitles']=[cue('pl','Wyszłam.')]
        self.assertEqual(role_clues(c.data)['speaker_gender']['value'],'female')
        c.data['target']['overlap']=True
        self.assertFalse(role_clues(c.data))
        c.data['target']['overlap']=False
        c.data['subtitles']=[cue('pl','– Wyszłam. – Wyszedłem.')]
        self.assertFalse(role_clues(c.data))
        c.data['subtitles']=[cue('es','¿Está usted lista?')]
        self.assertEqual(role_clues(c.data)['address_form']['value'],'formal')
