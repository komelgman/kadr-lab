import unittest
from pydantic import ValidationError
from engine.contracts import SessionCommand, StageCommand, PlaybackCommand, RecordingOptions

class ContractTests(unittest.TestCase):
    def payload(self):
        return dict(client='lab',mode='playback',source=dict(kind='file',path='private.mp4'),profile=dict(id='ru-single-voice-react',version='5'),range=dict(from_s=0,to_s=15))
    def test_strict_boundary_rejects_coercion_and_nonfinite(self):
        for value in [True,'15',float('nan'),float('inf')]:
            data=self.payload();data['range']['to_s']=value
            with self.subTest(value=value),self.assertRaises(ValidationError):SessionCommand.model_validate(data)
    def test_profiles_and_no_unknown_fields(self):
        data=self.payload()
        self.assertEqual(SessionCommand.model_validate(data).profile.version,'5')
        data['private']='secret'
        with self.assertRaises(ValidationError) as caught:SessionCommand.model_validate(data)
        self.assertNotIn('secret',str(caught.exception))
    def test_recording_requires_text_and_unique_known_audio_stages(self):
        for data in [dict(save_inputs=True),dict(save_text=1),dict(save_stage_audio=['mix','mix']),dict(save_stage_audio=['other'])]:
            with self.subTest(data=data),self.assertRaises(ValidationError):RecordingOptions.model_validate(data)
    def test_stage_and_playback_commands_have_domain_shape(self):
        for data in [dict(stage='synthesis'),dict(stage='mix',utterance_id='u'),dict(stage='translation',surprise=True)]:
            with self.subTest(data=data),self.assertRaises(ValidationError):StageCommand.model_validate(data)
        for data in [dict(command_seq=True,paused=True),dict(command_seq=1,action='seek'),dict(command_seq=1),dict(command_seq=1,rate=float('inf'))]:
            with self.subTest(data=data),self.assertRaises(ValidationError):PlaybackCommand.model_validate(data)
    def test_scene_and_continuous_are_distinct(self):
        data=self.payload();data['playback']={}
        with self.assertRaises(ValidationError):SessionCommand.model_validate(data)
        del data['range'];data['playback']=dict(position_s=0,rate=1,paused=False)
        self.assertEqual(SessionCommand.model_validate(data).playback.rate,1)

class ResultContractTests(unittest.TestCase):
    def test_stage_results_reject_invalid_times_and_unknown_envelope(self):
        from engine.contracts import StageResult
        for data in [dict(utterances=[],artifacts=[],ready_until_s=float('nan')),dict(utterances=[],artifacts=[],secret='private'),dict(utterances=[],artifacts=[dict(stage='mix',path='mix.wav',duration_s=True,offset_s=0)])]:
            with self.subTest(data=data),self.assertRaises(ValidationError):StageResult.model_validate(data)
