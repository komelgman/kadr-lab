"""Archived wave ownership, publication, corruption and restart."""
import json,tempfile,unittest,wave,struct,threading
from pathlib import Path
from unittest.mock import patch
from test_history_engine import HistoryEngineTests
from engine.audio_translation.sessions import SessionStore,APIError

class ArchiveAudioTests(HistoryEngineTests):
    def prepared(self,stages=None):
        payload=self.payload(True);payload['recording']['save_stage_audio']=stages or ['mix','tts_before_fit','tts_after_fit','original','speech','background']
        sid=self.store.create(payload)['session_id'];self.ready(sid)
        self.store.process(sid,dict(stage='translation'));self.ready(sid)
        self.store.process(sid,dict(stage='mix'));self.ready(sid)
        return sid
    def test_audio_survives_scene_cleanup_and_original_removal(self):
        sid=self.prepared(['mix']);self.store.cancel(sid);self.source.unlink();self.restart()
        self.assertTrue(hasattr(self.store,'artifacts'),'archive API missing')
        items=self.store.artifacts(sid,{'generation':1})['items']
        item=next(r for r in items if r['stage']=='mix' and r['availability']=='available')
        self.assertGreater(item['duration_s'],0);self.assertEqual(item['offset_s'],10)
        self.assertNotIn('path',item)
        key=item['url'].split('key=')[1]
        path,cancelled=self.store.archived_media(sid,item['artifact_id'],key)
        self.assertEqual(path.read_bytes()[:4],b'RIFF')
        self.assertFalse(list((self.root/'sessions'/sid).glob('*.wav')))

    def test_missing_and_modified_archive_have_explicit_reasons(self):
        sid=self.prepared(['mix']);self.store.cancel(sid)
        items=self.store.artifacts(sid,{'generation':1})['items'];item=next(r for r in items if r['availability']=='available')
        key=item['url'].split('key=')[1];p,_=self.store.archived_media(sid,item['artifact_id'],key)
        original=p.read_bytes();p.write_bytes(original[:-4]+b'BAD!')
        view=self.store.artifacts(sid,{'generation':1})['items']
        self.assertEqual(next(r for r in view if r['artifact_id']==item['artifact_id'])['reason'],'integrity_mismatch')
        p.unlink()
        self.assertEqual(next(r for r in self.store.artifacts(sid,{'generation':1})['items'] if r['artifact_id']==item['artifact_id'])['reason'],'file_missing')

    def test_new_owner_revokes_old_archive_key(self):
        sid=self.prepared(['mix']);self.store.cancel(sid)
        item=next(r for r in self.store.artifacts(sid,{'generation':1})['items'] if r['availability']=='available')
        old=item['url'].split('key=')[1];self.restart()
        with self.assertRaises(APIError) as error:self.store.archived_media(sid,item['artifact_id'],old)
        self.assertEqual(error.exception.status,403)

    def test_failed_publish_does_not_claim_an_available_file(self):
        sid=self.created();self.assertTrue(hasattr(self.store.history,'audio'),'audio archive missing')
        source=self.root/'publish.wav'
        with wave.open(str(source),'wb') as audio:
            audio.setnchannels(1);audio.setsampwidth(2);audio.setframerate(16000);audio.writeframes(b'\x00\x01'*16000)
        with patch('engine.audio_translation.history.audio.os.replace',side_effect=OSError('disk')) as rename:
            result=self.store.history.audio.publish(sid,1,dict(stage='mix',path=str(source),duration_s=1,offset_s=10),allowed=True)
            rename.assert_called_once()
        self.assertNotEqual(result['availability'],'available')

    def test_disabled_audio_has_no_archived_wave_and_explains_absence(self):
        sid=self.created(False);self.store.process(sid,dict(stage='translation'));self.ready(sid);self.store.process(sid,dict(stage='mix'));self.ready(sid)
        self.store.cancel(sid);self.restart()
        self.assertTrue(hasattr(self.store,'artifacts'),'archive API missing')
        items=self.store.artifacts(sid,{'generation':1})['items']
        self.assertTrue(all(r['availability']!='available' for r in items))
        self.assertTrue(any(r['reason']=='not_recorded' for r in items))
        self.assertFalse(list(self.store.history.directory.rglob('*.wav')))

    def test_older_text_version_does_not_receive_later_mix(self):
        payload=self.payload(True);payload['recording']['save_stage_audio']=['mix']
        sid=self.store.create(payload)['session_id'];self.ready(sid)
        version=self.store.snapshot(sid,generation=1)['utterances'][0]['revision_id']
        self.store.process(sid,dict(stage='translation'));self.ready(sid)
        self.store.process(sid,dict(stage='mix'));self.ready(sid)
        rows=self.store.artifacts(sid,dict(generation=1,utterance_id='u1',revision_id=version))['items']
        self.assertFalse(any(r['stage']=='mix' and r['availability']=='available' for r in rows))
        card=self.store.utterance(sid,'u1',generation=1,revision_id=version)
        self.assertFalse(any(c['stage']=='mix' for c in card['clips']))

    def test_foreign_artifact_and_bad_generation_are_rejected(self):
        sid=self.prepared(['mix']);item=next(r for r in self.store.artifacts(sid,{'generation':1})['items'] if r['availability']=='available')
        other=self.created()
        with self.assertRaises(APIError):self.store.archived_media(other,item['artifact_id'],item['url'].split('key=')[1])
        with self.assertRaises(APIError):self.store.artifacts(sid,{'generation':2**63})

def load_tests(loader,tests,pattern):
    return unittest.TestSuite(ArchiveAudioTests(name) for name in ArchiveAudioTests.__dict__ if name.startswith('test_'))
