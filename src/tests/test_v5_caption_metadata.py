import unittest
from engine.context.subtitles.text import parse


class SubtitleMetadata(unittest.TestCase):
    def test_vtt_names_and_inline_times(self):
        data='WEBVTT\n\nline7\n00:01.000 --> 00:03.000 align:start\n<v.a Анна><lang fr>Oui.</lang></v>\n<00:02.000><v Jean>Non.</v>'
        c=parse(data.encode(),'.vtt')[0]
        self.assertEqual((c.start_s,c.end_s),(1.,3.))
        self.assertEqual(c.text,'Oui.\nNon.')
        self.assertEqual(c.annotations['cue_id'],'line7')
        self.assertNotIn('speaker',c.annotations)
        self.assertEqual(c.annotations['parts'][0]['speaker'],'Анна')
        self.assertEqual(c.annotations['parts'][0]['language'],'fr')
        self.assertEqual(c.annotations['parts'][1]['start_s'],2.)
        self.assertEqual(c.annotations['parts'][1]['speaker'],'Jean')

    def test_srt_labels_and_directions_are_distinct(self):
        def read(line):
            return parse(('1\n00:00:01,000 --> 00:00:02,000\n'+line).encode(),'.srt')[0]
        c=read('АННА: [шёпотом] Я здесь.')
        self.assertEqual(c.text,'Я здесь.')
        self.assertEqual(c.annotations['speaker'],'АННА')
        self.assertEqual(c.annotations['directions'],['шёпотом'])
        self.assertEqual(read('[door slams]').annotations['kind'],'sound')
        self.assertNotIn('speaker',read('[door slams]').annotations)
        self.assertEqual(read('Время 12:30').text,'Время 12:30')
        pair=read('- JANE: Stop!\n- TOM: Wait!')
        self.assertEqual([p['speaker'] for p in pair.annotations['parts']],['JANE','TOM'])
        self.assertTrue(all('start_s' not in p for p in pair.annotations['parts']))

    def test_ass_and_ssa_respect_event_columns(self):
        for ext,key in [('.ass','Name'),('.ssa','Actor')]:
            data='[Events]\nFormat: Start, End, '+key+', Style, Text\nComment: 0:00:01.01,0:00:01.20,Bob,A,skip\nDialogue: 0:00:01.20,0:00:03.45,Anna,Offscreen,{\\i1}Wait, please!\\NNow.'
            c=parse(data.encode(),ext)[0]
            self.assertEqual((c.start_s,c.end_s,c.text),(1.2,3.45,'Wait, please!\nNow.'))
            self.assertEqual((c.annotations['speaker'],c.annotations['style']),('Anna','Offscreen'))
            self.assertIn('italic',c.annotations['emphasis'])

    def test_voice_metadata_passes_to_translation_and_synthesis_with_privacy(self):
        from engine.context.subtitles.context import caption_pool,select_captions
        from engine.context.subtitles.prompt import pack
        from engine.audio_translation.translation.results import materialize
        from engine.media.synthesis.service import speech_context
        from engine.audio_translation.history.store import archive_view
        from types import SimpleNamespace as S
        from tests.support_cycle import setup
        c,m,_=setup(text='I am here.')
        c.job['react_v5']={}
        track=S(source_id='f'*32,language='en',provider='file',offset_s=0.,sha256='a'*64,
                cues=parse(b'WEBVTT\n\n00:00.000 --> 00:01.000\n<v Nora>[whispering] I am here.', '.vtt'))
        job=dict(subtitle_sources=[track],subtitle_options=dict(mode='all',access='window'),range=dict(from_s=0,to_s=1))
        pool=caption_pool(job,0,1,'en')
        c.job['subtitle_options']=job['subtitle_options']
        c.data['subtitles']=select_captions(pool,c.data['target'],original='en')['cues']
        result=c.advance()
        self.assertNotIn('Nora',m.calls[-1]['system'])
        self.assertIn('I am here.',m.calls[-1]['system'])

        self.assertEqual(c.data['target']['speaker_id'],'A')
        row=materialize(dict(result,target=dict(c.data['target'],utterance_id='u1')),{'u1':{}})
        hint=speech_context(row)['subtitle_hints'][0]
        self.assertEqual((hint['annotations']['speaker'],hint['start_s'],hint['end_s']),('Nora',0.,1.))
        self.assertEqual(hint['annotations']['directions'],['whispering'])
        self.assertEqual(row['subtitle_context']['cues'][0]['overlap_s'],1.)
        for flag in [False,True]:
            view=archive_view(dict(utterances=[row]),flag)
            self.assertEqual('Nora' in str(view),flag)
            self.assertEqual('whispering' in str(view),flag)
            self.assertIn('overlap_s',view['utterances'][0]['subtitle_context']['cues'][0])

    def test_catalog_prioritizes_candidates_with_possible_speaker_labels(self):
        from engine.context.subtitles.catalogs import Catalogs
        import json
        def mock(url,**kwargs):
            return json.dumps(dict(data=[dict(attributes=dict(language='en',release='Film',hearing_impaired=flag,
                feature_details=dict(title='Film'),files=[dict(file_id=i,file_name='test.srt')] ))
                for i,flag in [(1,False),(2,True)]])).encode()
        result=Catalogs(allowed=['gestdown','opensubtitles'],request=mock,api_key='test').search(dict(catalog='opensubtitles',title='Film',languages=['en']))
        self.assertTrue(result['items'][0]['hearing_impaired'])
