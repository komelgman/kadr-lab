"""V5 regression checks, no media or model download."""
import unittest
from tests.support_cycle import setup
from tests.support_coordinator import event

PROFILE=dict(id='ru-single-voice-react',version='5')


class V5Tests(unittest.TestCase):
    def test_archive_and_drift_distinguish_direct_from_neutral_and_unknown(self):
        from engine.audio_translation.history.store import archive_reasoning
        from engine.audio_translation.history.drift import aggregate
        steps=archive_reasoning(dict(steps=[
            dict(action='translate',status='completed',direct=True,voice_supplied=True,
                 dialogue_supplied=True,facts_supplied=False,text='private'),
            dict(action='extract_facts',status='skipped',reason='budget_or_cost'),
            dict(action='check_translation',status='completed',review_status='unresolved')]))['steps']
        self.assertNotIn('private',str(steps))
        self.assertTrue(steps[0]['voice_supplied'])
        row=('a','s1','en',0,0,0,0,1)
        current=aggregate([], [(*row,steps),(*row,[])])[0]['current']
        routing=current['routing']
        self.assertEqual((routing['covered'],routing['direct'],routing['voice_supplied']),(1,1,1))
        self.assertEqual(routing['extraction'],{'budget_or_cost':1})
        self.assertEqual(routing['review'],{'unresolved':1})
        self.assertNotIn('routing',aggregate([], [row])[0]['current'])

    def test_review_edit_repeating_draft_is_unresolved(self):
        from evals.suites.dialogue_probes import review
        from unittest.mock import Mock
        model=Mock()
        model._chat.return_value=dict(issue='meaning',text='Да.')
        self.assertEqual(review(model,dict(lines=[dict(source='No.',draft='Да.')]))['status'],'unresolved')
        model._chat.return_value=dict(issue='none',text=None)
        copy=dict(source='Do it!',draft='Do it!',risk='source_copy')
        self.assertEqual(review(model,dict(lines=[copy]))['status'],'unresolved')
        self.assertEqual(review(model,dict(lines=[dict(source='Yes.',draft='Да.')]))['status'],'accepted')

    def test_voice_is_local_to_speaker_and_subordinate_to_evidence(self):
        from engine.audio_translation.reasoning.v5 import voice_hint
        from tests.support_coordinator import setup as coordinator
        row=dict(speaker_id='A',acoustic_class='male',overlap=False,
                 source_analysis=dict(basis='original_audio',availability='available',acoustic_score=.99))
        for patch in [dict(overlap=True),dict(speaker_id=None),dict(acoustic_class='unknown'),
                      dict(source_analysis=dict(row['source_analysis'],acoustic_score=.89))]:
            self.assertIsNone(voice_hint(dict(row,**patch)))
        d,m,_=coordinator()
        d.job=dict(react_v5={});d.enabled=set()
        src=event('one','I dreamed of it.','A',0.,1.)
        src['voice_hint']=voice_hint(row)
        d.submit(src,generation=1,audio_scope=(0.,1.))
        self.assertIn('A — мужской',m.calls[-1]['system'])
        self.assertEqual(m.calls[-1]['data'],src['text'])
        self.assertNotIn('адресат',m.calls[-1]['data'])
        self.assertNotIn('source_analysis',m.calls[-1]['system'])

    def test_scene_is_retained_without_extraction(self):
        c,m,_=setup(enabled=('reconcile',))
        c.job.update(react_v5={},_optional_until=4.5)
        c.data['target'].update(start_s=12.,end_s=13.)
        c.data['observations']=[event('p'+str(i),'Ready.','A',i,i+1) for i in range(12)]
        c.data['target']['voice_hint']=dict(gender='male',score=.99)
        out=c.advance()
        self.assertEqual([call['kind'] for call in m.calls],['llm.v5_translation'])
        self.assertEqual(m.calls[-1]['system'].count('"Ready."'),12)

        self.assertEqual(len(c.data['observations']),12)
        self.assertTrue(next(e for e in out['events'] if e['action']=='translate')['dialogue_supplied'])
        self.assertFalse(any(e['action']=='reconcile' and e['status']=='completed' for e in out['events']))

    def test_review_budget_decline_and_direct_translation_are_visible(self):
        c,m,_=setup(enabled=(),text='I have 4.')
        c.job.update(react_v5={},_optional_until=1.)
        out=c.advance()
        events={e['action']:e for e in out['events']}
        self.assertTrue(events['translate']['direct'])
        self.assertTrue({'extract_facts','check_translation','wait_context'}.isdisjoint(events))

    def test_synthesis_and_history_keep_group_and_referents_without_leaking_quotes(self):
        from engine.audio_translation.translation.results import materialize
        from engine.audio_translation.history.store import archive_view
        from engine.media.synthesis.service import speech_context
        proof=[dict(source_id='u1',quote='private dialogue')]
        facts=dict(addressee_candidates=[dict(id=k,evidence=proof) for k in ('A','B')],
                   referents=[dict(mention='private object',gender=dict(value='neuter',evidence=proof))])
        target=dict(utterance_id='u1',speaker_id='C',text='private dialogue',start_s=1.,end_s=2.)
        item=dict(version='5',language='en',target=target,status='finished',facts=facts,translation='Окно.',
                  source=dict(text=target['text'],source_ids=['u1']))
        row=materialize(item,{'u1':dict(addressee_id='old')})
        self.assertIsNone(row.get('addressee_id'))
        live=speech_context(row)
        self.assertEqual(live['addressee_candidates'],['A','B'])
        self.assertEqual(live['referents'],[dict(mention='private object',gender='neuter')])
        for save in (True,False):
            archived=archive_view(dict(utterances=[row]),save)['utterances'][0]['react_v5']
            self.assertEqual(archived['addressee_candidates'],['A','B'])
            self.assertEqual(archived['referents'][0]['gender'],'neuter')
            self.assertNotIn('private dialogue',str(archived))
            self.assertEqual('private object' in str(archived),save)

    def test_dense_prefetch_does_not_split_speech_at_a_moving_horizon(self):
        from engine.media.pcm import available
        from engine.media.recognition.speech_boundary import stream_end
        for horizon in (119.,120.,130.,300.):
            job=dict(streaming_input=lambda:horizon)
            end=stream_end(118.,0.,available(job,300.,300.),300.,10.,44100)
            self.assertEqual(end,min(horizon,128.))

    def test_runner_failure_is_bounded_and_cancelled_after_seek(self):
        from engine.audio_translation.translation.transport import RunnerError,required_translation
        from unittest.mock import Mock
        for status,calls in [(500,2),(400,1)]:
            self.assertEqual(RunnerError(status).code,'local_http_'+str(status))
            send=Mock(side_effect=RunnerError(status))
            with self.assertRaises(RunnerError):required_translation(send,lambda:None)
            self.assertEqual(send.call_count,calls)
        send=Mock(side_effect=RunnerError(500))
        with self.assertRaises(InterruptedError):required_translation(send,Mock(side_effect=InterruptedError))
        self.assertEqual(send.call_count,1)
        send=Mock(side_effect=ValueError('bad response'))
        with self.assertRaises(ValueError):required_translation(send,lambda:None)
        self.assertEqual(send.call_count,1)

    def test_unfinished_recognition_cannot_lower_drift_rate(self):
        from engine.audio_translation.history.drift import aggregate
        row=aggregate([], [('a','s1','en',0,1,0,0,1),('a','s2','en',0,0,0,0,0)])[0]['current']
        self.assertEqual((row['count'],row['missing'],row['rates']['late']),(1,1,1.))

    def test_waiting_cycle_does_not_inherit_another_lines_budget(self):
        from tests.support_coordinator import setup as coordinator
        d,m,_=coordinator()
        d.job=dict(react_v5=dict(reason_mode='local'),_optional_until=12.)
        d.enabled={'assemble'}
        d.costs.record(m.model_id,'extract_facts',.1)
        m._chat=lambda system,data,schema:dict(answer='1')
        d.submit(event('one','If you','A',0.,1.),generation=1,audio_scope=(0.,1.))
        c=d.entries[0]['cycle']
        d.job['_optional_until']=16.
        self.assertEqual(c.job['_optional_until'],12.)
        d.job=dict(react_v5=dict(reason_mode='local'),_optional_until=20.)
        d.tick(generation=1,audio_scope=(0.,2.))
        self.assertEqual(c.job['_optional_until'],12.)
        self.assertNotIn('_delivery_reserve',d.job)

    def test_drift_separates_language_and_version_and_preserves_coverage(self):
        from engine.audio_translation.history.drift import aggregate
        rows=[('v5/a','s1','en',0,0,0,0),('v5/a','s2','en',0,1,0,1),
              ('v5/a','s2','ko',1,0,1,0),('v5/b','s2','en',0,0,0,0)]
        summary=aggregate(rows[:1],rows[1:])
        self.assertEqual(len(summary),3)
        matched=next(r for r in summary if r['baseline'])
        self.assertEqual(matched['delta']['late'],1.)
        self.assertEqual(matched['current']['sources'],1)
        self.assertNotIn('s2',str(summary))

    def test_unverified_voice_and_group_are_not_one_addressee(self):
        from evals.suites.dialogue_probes import audience
        proofs=[dict(source_id='a',quote='Yes.'),dict(source_id='b',quote='Right.')]
        data=dict(addressee_candidates=[dict(id='A',evidence=[proofs[0]]),dict(id='B',evidence=[proofs[1]])])
        self.assertEqual(audience(data),data['addressee_candidates'])
        self.assertEqual(audience(dict(addressee_candidates=[dict(id='A',evidence=[])])),[])

    def test_assemble_uncertain_cut_uses_one_choice(self):
        c,m,_=setup(['assemble'],enabled=('assemble',),text='We cannot...')
        c.job.update(react_v5=dict(reason_mode='local'))
        c.data['target']['uncertain']=True
        self.assertEqual(c.advance(audio_scope=(0.,3.))['status'],'waiting_phrase')
        self.assertEqual([call['kind'] for call in m.calls],['llm.v5_reason'])
        out=c.advance(observation=event('next','go.', 'A',1.,2.),generation=1,audio_scope=(0.,3.))
        self.assertEqual(out['source']['source_ids'],['u1','next'])
        self.assertEqual(out['source']['text'],'We cannot go.')

    def test_v5_voice_fact_is_scoped_to_voice_and_proof(self):
        from engine.audio_translation.reasoning.v5 import scene_context
        fact=dict(value='female',evidence=[dict(source_id='a',quote='aunt')])
        row=dict(event('a','I am his aunt.','A',0.,1.),_language='en',_voice_fact=fact)
        for speaker,text,expected in [('A',row['text'],True),('B',row['text'],False),('A','Never.',False)]:
            dialogue,facts=scene_context(event('b','OK.',speaker,1.,2.),[dict(row,text=text)],'en')
            self.assertEqual(bool(facts),expected)
            self.assertNotIn('_voice_fact',dialogue[0])

    def test_expensive_reconcile_cannot_spend_translation_reserve(self):
        from tests.test_reduced_v5 import cycle,cue
        c,m=cycle('I left.',cue('I stayed.'))
        c.job.update(_optional_until=2.5)
        with unittest.mock.patch('engine.audio_translation.reasoning.decisions.request') as send:
            c.advance()
            send.assert_not_called()
        self.assertEqual(m._chat.call_count,1)

    def test_only_v5_translation_retries_a_runner_failure(self):
        from engine.audio_translation.translation import transport
        from engine.audio_translation.translation.provider import Translator
        from unittest.mock import patch
        with patch.object(Translator,'__init__',return_value=None):
            model=transport.make_translator('.',lambda:None)
        model.check=lambda:None
        model.url=model.model_id='fixture'
        model.measurements=dict(react_v5={})
        for kind in ('llm.v5_translation','llm.v5_reason','llm.v5_reconcile'):
            model.trace_kind=kind
            with self.subTest(kind=kind),patch.object(transport,'resident_chat',
                    side_effect=[transport.RunnerError(500),'ok']) as send:
                if kind=='llm.v5_translation':
                    self.assertEqual(model._chat('','text',{}),'ok')
                    self.assertEqual(send.call_count,2)
                else:
                    with self.assertRaises(transport.RunnerError):model._chat('','text',{})
                    self.assertEqual(send.call_count,1)

    def test_deadline_cancels_optional_only(self):
        from engine.audio_translation.translation.transport import checked_request
        import time
        job=dict(react_v5={},_optional_until=time.monotonic()-1)
        for kind in ('llm.semantic_context','llm.v5_reason','llm.v5_translation_check','llm.v5_reconcile'):
            with self.subTest(kind=kind),self.assertRaises(TimeoutError):
                checked_request(job,kind,lambda:None)()
        checked_request(job,'llm.v5_translation',lambda:None)()
        with self.assertRaises(InterruptedError):
            checked_request(job,'llm.semantic_context',lambda:(_ for _ in ()).throw(InterruptedError()))()

    def test_low_lead_never_uses_next_block_as_spendable_buffer(self):
        from engine.audio_translation.playback.playout_budget import Work,queue_limit
        def limit(lead):
            return queue_limit(0.,lead,{1:Work(69.)},1,float,.7,.3,.05)
        self.assertLess(limit(1.),1.)
        self.assertGreater(limit(65.),60.)
        self.assertEqual(limit(0.),0.)

    def test_native_local_chat_has_replica_link_and_never_closes_server_on_seek(self):
        from unittest.mock import patch
        from engine.audio_translation.translation.transport import make_translator
        from engine.audio_translation.translation.provider import Translator
        with patch.object(Translator,'__init__',return_value=None):
            t=make_translator(None,None)
        t.check=lambda:None;t.model_id='m';t.url='http://127.0.0.1';t.trace_map={'1':'row'}
        t.measurements={'react_v5':{}}
        with patch('engine.audio_translation.translation.transport.resident_chat',side_effect=InterruptedError) as native, \
             patch('engine.audio_translation.translation.transport.openai_chat') as old:
            with self.assertRaises(InterruptedError):t._chat('Choose',{'state':{}},{})
            old.assert_not_called()
            self.assertEqual(native.call_args.kwargs['utterance_ids'],['row'])

    def test_fragments(self):
        from evals.suites.v5_stream import cases,invoke
        for case in cases():
            self.assertEqual(invoke(case.input,{},None)[case.expected[0].path[0]],case.expected[0].value,case.id)

    def test_slow_first_reason_rechecked_once_after_other_probes(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from engine.audio_translation.reasoning.calibration import prepare
        from engine.audio_translation.reasoning.adaptive_costs import AdaptiveCosts
        costs=AdaptiveCosts()
        for action in ('extract_facts','translate','tts','check_translation','reconcile'):
            costs.record('local',action,.2)
        runtime=SimpleNamespace(v5_costs=costs,engine=SimpleNamespace(translator=SimpleNamespace(model_id='local')))
        job={'react_v5':{'reason_mode':'local'}}
        now=[0.]
        with patch('engine.audio_translation.reasoning.decisions.decide') as choose, patch('time.monotonic',side_effect=lambda:now[0]):
            def run(*args,**kwargs):
                now[0]+=5.87 if choose.call_count==1 else .58
            choose.side_effect=run
            for _ in range(2):prepare(runtime,job,lambda *a,**k:None,lambda:None)
            self.assertEqual(choose.call_count,2)
            self.assertAlmostEqual(costs.estimate('local','reason'),.58)
            costs.record('local','reason',4.)
            self.assertEqual(costs.estimate('local','reason'),4.)

    def test_optional_budget_reserves_later_speech(self):
        from engine.audio_translation.playback.playout_budget import Work,queue_limit
        tasks={1:Work(20.),2:Work(20.1),3:Work(60.)}
        self.assertAlmostEqual(queue_limit(10.,10.,tasks,1,float,.4,.2,0.),19.5)
        self.assertEqual(queue_limit(10.,10.,tasks,1,float,None,.2,0.),10.)

    def test_review_never_replaces_correct_numbers_with_new_ones(self):
        from evals.suites.dialogue_probes import review
        class BadReviewer:
            def _chat(self,*args):return dict(issue='meaning',text='42 дня')
        with self.assertRaises(ValueError):
            review(BadReviewer(),dict(lines=[dict(source='12 days',draft='12 дней')]))

    def test_v5_session_and_experiment_reject_cross_version_options(self):
        from engine.contracts import SessionCommand,PROFILES
        from engine.contracts import ProfileResolution
        from engine.audio_translation.workflows import configuration
        self.assertIn(PROFILE,PROFILES)
        source=dict(kind='file',path='clip.mp4')
        for cls,fields in [(SessionCommand,dict(client='lab',mode='playback')),
                           (ProfileResolution,dict(video_signature=[1,2,3,4]))]:
            payload=dict(fields,profile=PROFILE)
            if cls is SessionCommand:payload["source"]=source
            self.assertEqual(cls(**payload,react_v5={}).react_v5.reason_mode,'local')
            for opts in (dict(react_v4={}),dict(react_v5=dict(reason_mode='checks')),dict(react_v5=None)):
                with self.assertRaises(ValueError):cls(**payload,**opts)
            with self.assertRaises(ValueError):cls(**dict(payload,profile=dict(PROFILE,version='4')),react_v5={})
        self.assertEqual(configuration(PROFILE)['policy'],'react_v5')
        with self.assertRaises(ValueError):
            configuration(dict(PROFILE,version='4'))

    def test_plain_speech_one_call(self):
        from engine.audio_translation.reasoning.cycle import OPTIONAL
        c,m,_=setup(enabled=OPTIONAL,text='Good morning!')
        c.job['react_v5']=dict(reason_mode='local')
        result=c.advance(audio_scope=(0.,3.))
        self.assertEqual([x['kind'] for x in m.calls],['llm.v5_translation'])
        self.assertFalse(result['source']['uncertain'])
        self.assertTrue(next(e for e in result['events'] if e['action']=='translate')['direct'])

    def test_question_does_not_wait_for_another_speaker(self):
        c,m,_=setup(enabled=('assemble','reconcile'),text='Are you there?')
        c.job['react_v5']={}
        result=c.advance(audio_scope=(0.,1.))
        self.assertEqual(result['status'],'finished')
        self.assertEqual([r['kind'] for r in m.calls],['llm.v5_translation'])

    def test_v5_stream_history_and_seek(self):
        import tempfile
        from pathlib import Path
        from engine.audio_translation.sessions import SessionStore
        from tests.support_playback_integration import Pipeline
        from tests.test_streaming import until
        from engine.audio_translation.history.store import archive_view
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'clip.mp4';path.touch()
            p=Pipeline([event('a','Good morning!','A',1.,2.),event('b','Hello!','B',10.,11.)])
            store=SessionStore(Path(temp)/'sessions',p)
            try:
                sid=store.create(dict(client='lab',mode='playback',source=dict(kind='file',path=str(path)),
                    profile=PROFILE,playback=dict(position_s=0.,rate=1.,paused=False)))['session_id']
                for generation in (1,2):
                    if generation==2:
                        cached=store.playback(sid,dict(command_seq=1,position_s=9.))
                        self.assertEqual((cached['generation'],cached['ready_until_s']),(1,20.))
                        store.playback(sid,dict(action='seek',command_seq=2,position_s=9.))
                    state=until(lambda:(v if (v:=store.snapshot(sid))['generation']==generation and
                        (v['stage']=='complete' or v['state']=='failed') else None),8.)
                    self.assertEqual(state['stage'],'complete',state.get('message'))
                    self.assertEqual(state['scheduling']['policy'],'react_v5')
                    self.assertEqual(state['ready_until_s'],20.)
                    self.assertEqual(len(state['utterances']),3-generation)
                    row=archive_view(state,False)['utterances'][0]
                    self.assertTrue(row['react_v5']['steps'])
                    self.assertIsNone(row['translation_ru'])
            finally:store.close()
