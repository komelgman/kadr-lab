"""Evaluation must expose wrong answers, missing evidence and fixed denominators."""
import unittest


class EvalContractTests(unittest.TestCase):


    def test_unexecuted_cases_have_no_measured_rate_but_keep_the_denominator(self):
        from evals.scoring import summarize
        def row(status):
            return dict(suite='probe',reference_status='verified',status=status,expected=[],measurement_kind='not_measured')
        empty=summarize([row('not_run')])['probe']
        self.assertIsNone(empty['pass_rate'])
        self.assertEqual(empty['eligible'],1)
        self.assertEqual(empty['judgement_coverage'],0.)
        partial=summarize([row('passed'),row('not_run')])['probe']
        self.assertEqual(partial['pass_rate'],.5)
        self.assertEqual(partial['eligible'],2)

    def case(self, **changes):
        from evals.contracts import Case, Assertion
        values=dict(id='participants.ready',suite='participants',input={'text':'I am ready.'},
                    expected=[Assertion(name='gender',path=['gender'],value='unknown')],
                    origin='synthetic regression',rationale='No grammatical evidence in this source.')
        values.update(changes)
        return Case(**values)

    def test_boolean_decision_does_not_accept_integer_as_true(self):
        from evals.contracts import Assertion
        from evals.scoring import grade
        case=self.case(expected=[Assertion(name='decision',path=['decision'],value=True)])
        self.assertEqual(grade(case,{'decision':True})[0],'passed')
        self.assertEqual(grade(case,{'decision':1})[0],'failed')
        choices=self.case(expected=[Assertion(name='decision',path=['decision'],operator='one_of',value=[False])])
        self.assertEqual(grade(choices,{'decision':0})[0],'failed')
        nested=self.case(expected=[Assertion(name='decision',path=['decision'],value={'done':[True]})])
        self.assertEqual(grade(nested,{'decision':{'done':[1]}})[0],'failed')

    def test_wrong_not_applicable_is_a_failure_not_an_abstention_or_pass(self):
        from evals.scoring import grade
        status,checks=grade(self.case(),{'gender':'not_applicable'})
        self.assertEqual(status,'failed')
        self.assertEqual(checks[0]['actual'],'not_applicable')
        self.assertEqual(grade(self.case(),{'gender':'unknown'})[0],'passed')

    def test_unseen_translation_requires_review_but_known_wrong_one_fails(self):
        from evals.contracts import Assertion
        from evals.scoring import grade
        case=self.case(expected=[Assertion(name='meaning',path=['text'],operator='text',
            value=['Я не звонил.','Я не позвонил.'],wrong=['Я звонил.'])])
        self.assertEqual(grade(case,{'text':'я не звонил!'})[0],'passed')
        self.assertEqual(grade(case,{'text':'Я звонил.'})[0],'failed')
        self.assertEqual(grade(case,{'text':'Мне не довелось позвонить.'})[0],'needs_review')
        self.assertEqual(grade(case,{})[0],'failed')

    def test_question_presence_does_not_depend_on_the_question_wording(self):
        from evals.contracts import Assertion
        from evals.scoring import grade
        case=self.case(expected=[Assertion(name='audio question',path=['question'],operator='present',value=True)])
        self.assertEqual(grade(case,{'question':'Which beginning words were missed?'})[0],'passed')
        self.assertEqual(grade(case,{'question':' '})[0],'failed')
        self.assertEqual(grade(case,{'question':None})[0],'failed')

    def test_disputed_reference_cannot_create_an_automatic_quality_score(self):
        from evals.scoring import grade
        self.assertEqual(grade(self.case(reference_status='disputed'),{'gender':'unknown'}),('needs_review',[]))

    def test_case_rejects_unverifiable_gold_and_unknown_contract_fields(self):
        from pydantic import ValidationError
        with self.assertRaises(ValidationError):self.case(expected=[])
        with self.assertRaises(ValidationError):self.case(private_runtime_hack=True)

    def test_errors_review_and_not_run_remain_in_the_denominator(self):
        from evals.scoring import summarize
        rows=[dict(suite='participants',reference_status='verified',status=s,measurement_kind='mechanics',checks=[])
              for s in ['passed','failed','error','needs_review','not_run']]
        rows.append(dict(suite='participants',reference_status='disputed',status='needs_review',checks=[]))
        summary=summarize(rows)['participants']
        self.assertEqual((summary['planned'],summary['eligible']),(6,5))
        self.assertEqual(summary['pass_rate'],.2)
        self.assertEqual(summary['judgement_coverage'],.4)
        self.assertEqual(summary['model_quality_trials'],0)
        self.assertEqual(summary['disputed'],1)
        self.assertIsNone(summarize([rows[-1]])['participants']['pass_rate'])


if __name__=='__main__':unittest.main()
