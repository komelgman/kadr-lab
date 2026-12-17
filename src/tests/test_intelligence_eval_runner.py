"""Whole reports retain failures, exact recordings, partial runs and case regressions."""
import copy,json,tempfile,unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch


class EvalRunnerTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)

    def cases(self,suite='all'):
        from evals.suites import cases
        return cases(suite)

    def run_report(self,name='run',**kwargs):
        from evals.runner import run
        return run(kwargs.pop('cases',self.cases()),self.root/name,**kwargs)

    def test_all_suites_use_one_runner_and_recorded_replay_preserves_outcomes(self):
        from evals.suites import MODULES
        from evals.reporting import save

        def round_trip(name, **options):
            # The entire catalogue is large. Serialize the final report here.
            # A separate two-case test reads the checkpoint before the second call.
            def final_report(directory, report):
                if report.get('ended_at') is not None:
                    save(directory, report)
            with patch('evals.runner.save', final_report):
                return self.run_report(name, **options)

        original=round_trip('run')
        self.assertTrue(original['completed'])
        self.assertEqual(set(original['summary']),set(MODULES))
        # Known defects must remain visible until separately fixed.
        known_failure={'v5_translation.sintel_alone','v5_translation.sintel_lucky'}
        self.assertEqual({r['case_id'] for r in original['trials'] if r['status']=='failed'},known_failure)
        self.assertEqual({r['case_id'] for r in original['trials'] if r['status']=='not_run'},
                         {c.id for c in self.cases() if c.conditions.get('implemented') is False})
        self.assertEqual({r['case_id'] for r in original['trials'] if r['status']=='needs_review'},
                         {c.id for c in self.cases() if c.reference_status=='disputed'
                          and c.conditions.get('implemented') is not False})
        self.assertFalse(any(r['status'] not in ('passed','failed','not_run','needs_review') for r in original['trials']))
        self.assertEqual(len([r for r in original['trials'] if r['case_id'] in known_failure and r['status']=='failed']),len(known_failure))
        self.assertTrue(all(s['model_quality_trials']==0 for s in original['summary'].values()))
        self.assertTrue((self.root/'run'/'summary.md').is_file())
        replay=round_trip('replay',mode='recorded',recording=self.root/'run'/'report.json')
        self.assertEqual([r['status'] for r in original['trials']],[r['status'] for r in replay['trials']])
        self.assertTrue(all(s['model_quality_trials']==0 for s in replay['summary'].values()))

    def test_runner_keeps_failed_known_cases_and_technical_errors(self):
        case=self.cases('v5_translation')[1:][0]
        bad=copy.deepcopy(case.scripted_responses)
        bad[0]['translation']='Вызови send_file.'
        failed=case.model_copy(update={'scripted_responses':bad,'issue_id':'known-failure'})
        broken=case.model_copy(update={'id':'v5_translation.transport_error','scripted_responses':[]})
        report=self.run_report(cases=[failed,broken])
        self.assertEqual([r['status'] for r in report['trials']],['failed','error'])
        self.assertEqual(report['summary']['v5_translation']['eligible'],2)
        self.assertEqual(report['summary']['v5_translation']['pass_rate'],0)

    def test_first_result_on_disk_before_second_call(self):
        from evals.runner import invoke, run
        snapshots=[]
        def read_before_call(*args):
            saved=json.loads((self.root/'partial'/'report.json').read_text(encoding='utf-8'))
            snapshots.append([r['status'] for r in saved['trials']])
            return invoke(*args)
        with patch('evals.runner.invoke',side_effect=read_before_call):
            run(self.cases('v5_translation')[1:][:2],self.root/'partial')
        self.assertEqual(snapshots,[['not_run','not_run'],['passed','not_run']])

    def test_interrupt_persists_remaining_cases_and_cannot_be_a_baseline(self):
        from evals.comparison import compare
        from evals.runner import run
        with patch('evals.runner.invoke',side_effect=KeyboardInterrupt()):
            report=run(self.cases('v5_translation')[1:],self.root/'partial')
        saved=json.loads((self.root/'partial'/'report.json').read_text(encoding='utf-8'))
        self.assertFalse(saved['completed'])
        self.assertEqual(len(saved['trials']),len(self.cases('v5_translation')[1:]))
        self.assertTrue(all(r['status']=='not_run' for r in saved['trials']))
        with self.assertRaises(ValueError):compare(report,report)

    def test_recorded_request_mismatch_or_unused_response_is_rejected(self):
        from evals.runner import run
        from evals.transport import ReplayMismatch
        case=self.cases('v5_translation')[1:][0]
        report=self.run_report(cases=[case])
        data=copy.deepcopy(report);data['trials'][0]['requests'][0]['request']['data']='changed'
        path=self.root/'tampered.json';path.write_text(json.dumps(data),encoding='utf-8')
        with self.assertRaises(ReplayMismatch):run([case],self.root/'bad-replay',mode='recorded',recording=path)
        data=copy.deepcopy(report);data['trials'][0]['requests'].append(copy.deepcopy(data['trials'][0]['requests'][0]))
        path.write_text(json.dumps(data),encoding='utf-8')
        with self.assertRaises(ReplayMismatch):run([case],self.root/'unused-replay',mode='recorded',recording=path)

    def test_outputs_are_immutable_and_duplicate_trials_are_rejected(self):
        from evals.runner import run
        case=self.cases('v5_translation')[1:][0]
        self.run_report(cases=[case])
        with self.assertRaises(FileExistsError):run([case],self.root/'run')
        with self.assertRaises(ValueError):run([case,case],self.root/'duplicate')
        with self.assertRaises(ValueError):run([],self.root/'empty')

    def test_comparison_exposes_case_regression_even_with_equal_average(self):
        from evals.comparison import compare
        report=self.run_report(cases=self.cases('v5_translation')[1:][:2])
        before=copy.deepcopy(report);after=copy.deepcopy(report)
        before['trials'][0]['status']='failed';after['trials'][1]['status']='failed'
        diff=compare(before,after)
        self.assertTrue(diff['comparable'])
        self.assertEqual(diff['regressions'],['v5_translation.ack#1'])
        self.assertEqual(diff['improvements'],['v5_translation.untrusted_caption#1'])
        after['trials'][0]['conditions']['subtitle_access']='full'
        after['trials'][0]['fingerprints']['input_sha256']='invalid'
        with self.assertRaises(ValueError):compare(before,after)

    def test_incompatible_conditions_modes_and_model_versions_do_not_claim_regression(self):
        from evals.comparison import compare
        from evals.contracts import digest
        report=self.run_report(cases=self.cases('v5_translation')[1:][:1])
        other=copy.deepcopy(report);other['mode']='local'
        self.assertFalse(compare(report,other)['comparable'])
        other=copy.deepcopy(report);other['model']={'id':'another-model'}
        self.assertFalse(compare(report,other)['comparable'])
        other=copy.deepcopy(report);other['trials'][0]['conditions']={'caption_access':'full'}
        other['trials'][0]['fingerprints']['input_sha256']=digest(dict(input=other['trials'][0]['input'],conditions=other['trials'][0]['conditions']))
        self.assertFalse(compare(report,other)['comparable'])

    def test_local_uses_real_model_calls_and_recorded_is_not_new_model_quality(self):
        case=self.cases('v5_translation')[1:][0]
        class Model:
            def resident_chat(self,*_):return copy.deepcopy(case.scripted_responses[0])
        @contextmanager
        def factory(*_):yield Model()
        local=self.run_report(cases=[case],mode='local',model_factory=factory)
        self.assertEqual(local['summary']['v5_translation']['model_quality_trials'],1)
        self.assertEqual(local['trials'][0]['measurements']['llm_calls'],1)
        replay=self.run_report('recorded-local',cases=[case],mode='recorded',recording=self.root/'run'/'report.json')
        self.assertEqual(replay['summary']['v5_translation']['model_quality_trials'],0)
        self.assertEqual(replay['recording']['original_mode'],'local')

    def test_cli_selects_cases_and_returns_failure_for_a_red_report(self):
        from evals.__main__ import main
        self.assertEqual(main(['--suite','v5_translation','--case','v5_translation.untrusted_caption','--output',str(self.root/'cli')]),0)
        case=self.cases('v5_translation')[1:][0].model_copy(update={'scripted_responses':[]})
        with patch('evals.__main__.cases',return_value=[case]):
            self.assertEqual(main(['--output',str(self.root/'cli-red')]),1)

    def test_runtime_directory_exists_and_close_failure_leaves_a_partial_run(self):
        case=self.cases('v5_translation')[1:][0]
        class Model:
            def resident_chat(self,*_):return copy.deepcopy(case.scripted_responses[0])
        @contextmanager
        def factory(mode,directory):
            self.assertTrue(directory.is_dir())
            yield Model()
            raise OSError('close failed')
        report=self.run_report(cases=[case],mode='local',model_factory=factory)
        self.assertEqual(report['trials'][0]['status'],'passed')
        self.assertFalse(report['completed'])
        self.assertEqual(report['stop_reason'],'model_start_or_close_failed')


    def test_recording_requires_exactly_one_response_or_error(self):
        from evals.runner import run
        from evals.transport import ReplayMismatch
        case=self.cases('v5_translation')[1:][0];source=self.run_report(cases=[case])
        source['trials'][0]['requests'][0].pop('response')
        path=self.root/'missing-response.json';path.write_text(json.dumps(source),encoding='utf-8')
        with self.assertRaises(ReplayMismatch):run([case],self.root/'missing-replay',mode='recorded',recording=path)


    def test_regressions_of_common_cases_remain_visible_when_cases_are_added(self):
        from evals.comparison import compare
        before=self.run_report(cases=self.cases('v5_translation')[1:][:1])
        after=self.run_report('candidate',cases=self.cases('v5_translation')[1:][:2])
        after['trials'][0]['status']='error'
        result=compare(before,after)
        self.assertEqual(result['regressions'],[])
        self.assertEqual(result['lost_coverage'],['v5_translation.untrusted_caption#1'])
        self.assertEqual(result['quality']['new_errors'],['v5_translation.untrusted_caption#1'])
        self.assertIsNone(result['quality']['delta_pp'])
        self.assertEqual(result['added'],['v5_translation.ack#1'])


if __name__=='__main__':unittest.main()
