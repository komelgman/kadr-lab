"""Regressions from the single fresh-context slice5 review."""
import copy,io,json,os,unittest,wave
from unittest.mock import patch,MagicMock
from test_history_engine import HistoryEngineTests
from engine.audio_translation.sessions import APIError

class ReviewHistoryTests(HistoryEngineTests):
    def two_rows(self,details=False):
        recognize=self.pipe.recognize
        def recognize_two(*args):
            value=recognize(*args);second=copy.deepcopy(value['utterances'][0])
            second.update(utterance_id='u2',start_s=12,end_s=13)
            value['utterances'].append(second);return value
        self.pipe.recognize=recognize_two
        payload=self.payload(True);payload['recording'].update(save_inputs=details,save_stage_audio=['mix','tts_before_fit','tts_after_fit'])
        sid=self.store.create(payload)['session_id'];self.ready(sid);return sid
    def available(self,sid,**filters):return [i for i in self.store.artifacts(sid,dict(generation=1,**filters))['items'] if i['availability']=='available']
    def calls(self,sid,**filters):return [r['operation'] for r in self.store.trace(sid,filters)['items'] if 'operation' in r]
    def wave_file(self,name='wave.wav',seconds=1):
        p=self.root/name
        with wave.open(str(p),'wb') as f:
            f.setnchannels(1);f.setsampwidth(2);f.setframerate(16000);f.writeframes(b'\0\1'*round(16000*seconds))
        return p
    def test_failed_raw_and_two_input_memberships_are_preserved(self):
        from engine.audio_translation.translation.transport import openai_chat
        sid=self.two_rows(True);recorder=self.store.recorder(self.store.jobs[sid])
        replies=[json.dumps({'choices':[{'finish_reason':'length','message':{'content':'{}'}}]}),'not-json']
        for raw in replies:
            response=MagicMock();response.__enter__.return_value.read.return_value=raw.encode()
            with patch('engine.audio_translation.translation.transport.build_opener') as opener:
                opener.return_value.open.return_value=response
                with self.assertRaises(ValueError):openai_chat('http://unused','model','rules',{'lines':[{'id':1},{'id':2}]},{},lambda:None,lambda:None,trace=recorder,utterance_ids=['u1','u2'])
        recorder.bind(1)
        calls=[c for c in self.calls(sid,utterance_id='u2') if c['kind']=='llm.chat' and c['status']=='failed']
        self.assertEqual({c['details']['raw_response'] for c in calls},set(replies))
        self.assertTrue(all(c['utterance_ids']==['u1','u2'] for c in calls))
    def test_failed_and_cancelled_stages_remain_in_both_cards(self):
        sid=self.two_rows();self.pipe.translation_error=True
        self.store.process(sid,{'stage':'translation'});self.ready(sid)
        for uid in ['u1','u2']:
            self.assertTrue(any(c['kind']=='stage.translation' and c['status']=='failed' for c in self.calls(sid,utterance_id=uid)))
        self.pipe.translation_error=False;self.pipe.gate.clear();self.store.process(sid,{'stage':'translation'})
        import time
        for _ in range(100):
            if any(c['kind']=='stage.translation' and c['status']=='running' for c in self.calls(sid)):break
            time.sleep(.01)
        self.store.cancel(sid);self.pipe.gate.set()
        for _ in range(100):
            if any(c['status']=='cancelled' for c in self.calls(sid,utterance_id='u2')):break
            time.sleep(.01)
        self.assertTrue(any(c['status']=='cancelled' for c in self.calls(sid,utterance_id='u2')))
        self.assertTrue(all(c['details'] is None for c in self.calls(sid)))
    def test_manual_synthesis_is_not_attributed_to_other_rows(self):
        sid=self.two_rows();self.store.process(sid,{'stage':'translation'});self.ready(sid)
        self.store.process(sid,{'stage':'synthesis','utterance_id':'u2'});self.ready(sid)
        self.assertFalse(any(c['kind']=='stage.synthesis' for c in self.calls(sid,utterance_id='u1')))
        self.assertTrue(any(c['kind']=='stage.synthesis' for c in self.calls(sid,utterance_id='u2')))
    def test_new_translation_hides_old_tts_but_old_revision_remains(self):
        sid=self.two_rows();self.store.process(sid,{'stage':'translation'});self.ready(sid)
        self.store.process(sid,{'stage':'synthesis','utterance_id':'u1'});self.ready(sid)
        old=self.store.snapshot(sid,1)['utterances'][0]['revision_id']
        first=next(i for i in self.available(sid) if i['stage']=='tts_before_fit')
        self.store.process(sid,{'stage':'translation'});self.ready(sid)
        self.assertFalse(any(i['stage']=='tts_before_fit' for i in self.available(sid)))
        self.assertEqual(next(i for i in self.available(sid,utterance_id='u1',revision_id=old) if i['stage']=='tts_before_fit')['artifact_id'],first['artifact_id'])
        self.store.process(sid,{'stage':'synthesis','utterance_id':'u1'});self.ready(sid)
        latest=next(i for i in self.available(sid) if i['stage']=='tts_before_fit')
        self.assertNotEqual(latest['artifact_id'],first['artifact_id'])
    def test_tts_survives_mix_version_but_not_a_reset_or_failed_publish(self):
        sid=self.two_rows();self.store.process(sid,{'stage':'translation'});self.ready(sid)
        self.store.process(sid,{'stage':'synthesis','utterance_id':'u1'});self.ready(sid)
        self.store.process(sid,{'stage':'mix'});self.ready(sid)
        current=self.store.snapshot(sid,1)['utterances'][0]['revision_id']
        self.assertTrue(any(i['stage']=='tts_before_fit' for i in self.available(sid,utterance_id='u1',revision_id=current)))
        # Same generation without a mix: the reset is a boundary even when the
        # next voice/duration metadata is identical and a later WAV is missing.
        job=self.store.jobs[sid];job['view']['outputs'].pop('mix',None)
        self.store.process(sid,{'stage':'translation'});self.ready(sid)
        self.store.process(sid,{'stage':'synthesis','utterance_id':'u1'});self.ready(sid)
        latest=next(i for i in self.available(sid) if i['stage']=='tts_before_fit')
        path,_=self.store.archived_media(sid,latest['artifact_id'],latest['url'].split('key=')[1]);path.unlink()
        self.assertFalse(any(i['stage']=='tts_before_fit' for i in self.available(sid)))
    def test_window_mix_is_only_linked_to_overlapping_rows(self):
        sid=self.two_rows();path=self.wave_file()
        self.store.history.audio.publish(sid,1,dict(stage='mix',path=path,duration_s=1,offset_s=12))
        self.assertFalse(any(i['stage']=='mix' for i in self.available(sid,utterance_id='u1',revision_id=self.store.snapshot(sid,1)['utterances'][0]['revision_id'])))
        self.assertTrue(any(i['stage']=='mix' for i in self.available(sid,utterance_id='u2')))
    def test_truncated_wave_is_not_published(self):
        sid=self.two_rows();path=self.wave_file();path.write_bytes(path.read_bytes()[:48])
        value=self.store.history.audio.publish(sid,1,dict(stage='mix',path=path,duration_s=1,offset_s=10))
        self.assertEqual(value['availability'],'unavailable')
    def test_content_change_with_restored_mtime_is_detected(self):
        sid=self.two_rows();p=self.wave_file();self.store.history.audio.publish(sid,1,dict(stage='mix',path=p,duration_s=1,offset_s=10))
        item=next(i for i in self.available(sid) if i['stage']=='mix');key=item['url'].split('key=')[1]
        path,_=self.store.archived_media(sid,item['artifact_id'],key);stat=path.stat()
        with path.open('r+b') as f:f.seek(47);f.write(b'X')
        os.utime(path,ns=(stat.st_atime_ns,stat.st_mtime_ns))
        with self.assertRaises(APIError):self.store.archived_media(sid,item['artifact_id'],key)
        value=next(i for i in self.store.artifacts(sid,{'generation':1})['items'] if i['artifact_id']==item['artifact_id'])
        self.assertEqual(value['reason'],'integrity_mismatch')

def load_tests(loader,tests,pattern):
    return unittest.TestSuite(ReviewHistoryTests(name) for name in ReviewHistoryTests.__dict__ if name.startswith('test_'))
