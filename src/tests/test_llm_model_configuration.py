"""A quantization choice must reach warmup, both transports and provenance."""
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
from engine.audio_translation.translation.provider import MODEL

Q6='hf.co/Vikhrmodels/QVikhr-3-8B-Instruction-GGUF:Q6_K'


class ModelConfigurationTests(unittest.TestCase):
    def test_batch_size_reaches_preload_and_native_v5_requests(self):
        import json
        from engine.audio_translation.translation.provider import Translator
        from engine.audio_translation.translation.transport import resident_chat
        client=SimpleNamespace(url='http://127.0.0.1:1234',model_id=MODEL,check=lambda:None)
        with patch('urllib.request.urlopen') as send:
            send.return_value.__enter__.return_value.read.return_value=b'{}'
            Translator.preload(client)
            preload=json.loads(send.call_args.args[0].data)
        with patch('http.client.HTTPConnection') as connection:
            response=connection.return_value.getresponse.return_value.__enter__.return_value
            response.status=200
            response.read.return_value=b'{"message":{"content":"{}"}}'
            resident_chat(client.url,MODEL,'system',{}, {},client.check)
            chat=json.loads(connection.return_value.request.call_args.args[2])
        for payload in (preload,chat):
            self.assertEqual(payload['options']['num_ctx'],4096)
            self.assertEqual(payload['options'].get('num_batch'),512)

    def test_lab_trial_model_only_affects_current_launch(self):
        import os,tempfile,json,sys
        from lab.adapters.engine import EngineClient
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'whisper-large-v3-turbo').mkdir(parents=True)
            config=dict(components=tmp,python=sys.executable,llm_model=MODEL)
            (root/'engine-runtime.json').write_text(json.dumps(config),encoding='utf8')
            client=EngineClient(root,root)
            with patch.dict(os.environ,KADR_LAB_LLM_MODEL='qwen3.5:4b-q8_0'):
                self.assertEqual(client.configuration()['llm_model'],'qwen3.5:4b-q8_0')
            self.assertEqual(json.loads((root/'engine-runtime.json').read_text()),config)

    def test_capture_identity_from_actual_private_server_once(self):
        import os,tempfile
        from engine.audio_translation.translation import provider
        with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,KADR_OLLAMA_DIR=tmp,OLLAMA_MODELS=tmp):
            exe=Path(tmp)/'ollama.exe'
            exe.touch()
            with patch.object(provider.subprocess,'Popen') as start,patch.object(provider.urllib.request,'urlopen') as read:
                start.return_value.poll.return_value=None
                read.return_value.__enter__.return_value.read.side_effect=[
                    '{"models":[{"name":"another","digest":"wrong"},{"name":"'+MODEL+'","digest":"'+'a'*64+'"}]}',
                    '{"version":"0.40.22"}']
                instance=provider.Translator(tmp,lambda:None)
                try:
                    self.assertEqual(instance.inference['version'],'0.40.22')
                    self.assertEqual(instance.inference['model_digest'],'a'*64)
                    self.assertEqual(instance.inference['flash_attention_requested'],provider.flash_attention_for(MODEL))
                    self.assertEqual([c.args[0] for c in read.call_args_list],
                                     [instance.url+'/api/tags',instance.url+'/api/version'])
                finally:
                    start.return_value.poll.return_value=0
                    instance.close()

    def test_windows_q8_runner_and_recorded_backend_use_same_attention_policy(self):
        """kadr-v5-runner-001. The private server, not the desktop environment, owns the switch."""
        import os,tempfile
        from engine.audio_translation.translation import provider
        from engine.pipeline import LocalPipeline
        with patch.dict(os.environ,KADR_Q8_DISABLE_FLASH_ATTENTION='0'):
            self.assertTrue(provider.flash_attention_for(MODEL,platform='nt'))
            self.assertNotIn('flash_attention',LocalPipeline('.').history_configuration()['model_revisions']['llm'])
        with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,KADR_OLLAMA_DIR=tmp,OLLAMA_MODELS=tmp,OLLAMA_FLASH_ATTENTION='1',
                                                            KADR_Q8_DISABLE_FLASH_ATTENTION='1'):
            self.assertFalse(provider.flash_attention_for(MODEL,platform='nt'))
            self.assertTrue(provider.flash_attention_for(MODEL,platform='posix'))
            self.assertTrue(provider.flash_attention_for(Q6,platform='nt'))
            exe=Path(tmp)/'ollama.exe'
            exe.touch()
            for model in (MODEL,Q6):
                with patch.object(provider.subprocess,'Popen') as start,patch.object(provider.urllib.request,'urlopen') as read:
                    start.return_value.poll.return_value=None
                    read.return_value.__enter__.return_value.read.return_value='{"models":[{"name":"'+model+'"}]}'
                    instance=provider.Translator(tmp,lambda:None,model=model)
                    start.return_value.poll.return_value=0
                    instance.close()
                env=start.call_args.kwargs['env']
                expected=provider.flash_attention_for(model)
                self.assertEqual(env['OLLAMA_FLASH_ATTENTION'],str(int(expected)))
                self.assertEqual(env['OLLAMA_CONTEXT_LENGTH'],'4096')
                if model==MODEL:
                    self.assertEqual(env['OLLAMA_NUM_PARALLEL'],'2')
                    self.assertEqual(env.get('LLAMA_ARG_CONT_BATCHING'),'1')
                self.assertEqual(os.environ['OLLAMA_FLASH_ATTENTION'],'1')
                config=LocalPipeline(tmp,llm_model=model).history_configuration()
                self.assertEqual(config['model_revisions']['llm'].get('flash_attention',True),expected)


    def test_explicit_model_is_part_of_runtime_provenance(self):
        from engine.pipeline import LocalPipeline
        rt=LocalPipeline('.',llm_model=Q6)
        self.assertEqual(rt.history_configuration()['model_revisions']['llm']['model'],Q6)
        self.assertEqual(LocalPipeline('.').history_configuration()['model_revisions']['llm']['model'],MODEL)

    def test_both_transports_use_the_instance_model(self):
        from engine.audio_translation.translation.transport import make_translator
        def initialize(instance,directory,check,model=MODEL):instance.model_id=model;instance.check=check;instance.url='http://127.0.0.1:1'
        with patch('engine.audio_translation.translation.provider.Translator.__init__',new=initialize):
            translator=make_translator(Path('.'),lambda:None,model=Q6)
        with patch('engine.audio_translation.translation.transport.resident_chat',return_value={}) as native,patch('engine.audio_translation.translation.transport.openai_chat',return_value={}) as compatible:
            translator.resident_chat('rules',{},{});translator._chat('rules',{},{} )
        self.assertEqual(native.call_args.args[1],Q6);self.assertEqual(compatible.call_args.args[1],Q6)

    def test_preparation_passes_the_selected_model_and_reuses_it(self):
        from engine.audio_translation.translation.service import prepare
        engine=SimpleNamespace(translator=None,runtime_directory=Path('.'))
        rt=SimpleNamespace(ensure=lambda *a:engine,check=lambda:None,llm_model=Q6)
        translator=Mock(model=Q6);translator.process.poll.return_value=None
        with patch('engine.audio_translation.translation.transport.make_translator',return_value=translator) as make:
            prepare(rt,{},Mock(),lambda:None);prepare(rt,{},Mock(),lambda:None)
        make.assert_called_once_with(Path('.'),unittest.mock.ANY,model=Q6)
        translator.preload.assert_called_once()



if __name__=='__main__':unittest.main()
