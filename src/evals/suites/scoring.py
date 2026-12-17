"""Regression cases for correctness of evaluation verdicts."""
from evals import source_annotations
from evals.contracts import Assertion, Case


def cases(suite='scoring'):
    values = [Case(
        id='scoring.'+name, suite=suite, target='mechanics',
        origin='evaluation audit, 2026-12-12',
        rationale='A number is not a boolean decision, including in alternatives and nested results.',
        input=dict(operator=operator, expected=expected, actual=actual),
        expected=[Assertion(name='invalid answer rejected', path=['verdict'], value='failed')],
        issue_id='kadr-eval-boolean-number-20261212',
    ) for name,operator,expected,actual in (
        ('boolean_true_number', 'equals', True, 1),
        ('boolean_false_choice_number', 'one_of', [False], 0),
        ('boolean_nested_number', 'equals', {'done':[True]}, {'done':[1]}),
    )]
    values.append(Case(id='scoring.unexecuted_rate',suite=suite,target='mechanics',
        origin='unimplemented assembly suite reported as zero percent, 2026-12-12',
        issue_id='kadr-q-unexecuted-rate-20261212',
        rationale='A suite with no executed cases has no measured pass rate; retain its planned denominator and zero coverage.',
        input=dict(probe='unexecuted_summary'),expected=[
            Assertion(name='unmeasured rate',path=['pass_rate'],value=None),
            Assertion(name='one unrun case',path=['not_run'],value=1),
            Assertion(name='zero judgement coverage',path=['judgement_coverage'],value=0.)]))
    values.append(Case(id='scoring.report_extended_windows_lock',suite=suite,target='mechanics',
        origin='incomplete model pilot after WinError 5 persisted through five replacement attempts, 2026-12-12',
        issue_id='kadr-i-v4-eval-report-winerror5-20261212',
        reference_context=dict(scope='simulated sharing violation, not a guarantee about Windows lock duration'),
        rationale='A bounded transient Windows sharing violation lasting five attempts must not discard the next successfully saved report.',
        input=dict(probe='report_extended_windows_lock',failures=5),expected=[
            Assertion(name='new report saved',path=['saved'],value=True),
            Assertion(name='replacement attempts',path=['attempts'],value=6)]))
    return source_annotations(values)


def invoke(inputs, conditions, translator):
    from evals.scoring import grade, summarize
    if inputs.get('probe')=='report_extended_windows_lock':
        import json,tempfile
        from pathlib import Path
        from unittest.mock import patch
        from evals.reporting import write_json
        calls=[];real_replace=Path.replace
        def delayed(path,target):
            calls.append(None)
            if len(calls)<=inputs['failures']:
                error=PermissionError(13,'simulated Windows lock');error.winerror=5
                raise error
            return real_replace(path,target)
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'report.json';path.write_text('{"old":true}',encoding='utf-8')
            try:
                with patch.object(Path,'replace',delayed),patch('time.sleep'):
                    write_json(path,{'new':True})
            except PermissionError:pass
            saved=json.loads(path.read_text(encoding='utf-8')).get('new') is True
        return dict(saved=saved,attempts=len(calls))
    if inputs.get('probe')=='unexecuted_summary':
        return summarize([dict(suite='probe',reference_status='verified',status='not_run',expected=[],
                               measurement_kind='not_measured')])['probe']
    probe=Case(id='probe.boolean', suite='scoring', target='mechanics',
               origin='nested scoring control', rationale='Boolean and number differ.', input={},
               expected=[Assertion(name='decision', path=['decision'], operator=inputs['operator'], value=inputs['expected'])])
    return dict(verdict=grade(probe, {'decision': inputs['actual']})[0])
