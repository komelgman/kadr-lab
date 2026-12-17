import unittest
from unittest.mock import patch

from evals.comparison import compare


class Quality(unittest.TestCase):
    def test_recovery_is_not_a_correction(self):
        before = ['error','passed','not_run','passed','failed','passed','needs_review','failed','failed']
        after = ['passed','error','failed','passed','passed','failed','passed','failed','passed']
        def index(report):
            return {(str(i),1): dict(suite='samples',revision=1,fingerprints={},status=s,checks=[])
                    for i,s in enumerate(report['statuses'])}
        with patch('evals.comparison.index',side_effect=index), patch('evals.comparison.summarize'):
            diff=compare(dict(statuses=before,grader='v1'),dict(statuses=after,grader='v1'))
            self.assertEqual(diff['improvements'], ['4#1','8#1'])
            self.assertEqual(diff['regressions'], ['5#1'])
            self.assertEqual(diff['quality']['paired'],5)
            self.assertEqual(diff['quality']['delta_pp'],20)
            self.assertEqual(diff['quality']['lost_coverage'],['1#1'])
            self.assertEqual(diff['quality']['gained_coverage'],['0#1','2#1','6#1'])
            self.assertEqual(diff['quality']['stable_incorrect'],['7#1'])
            changed=compare(dict(statuses=before,grader='v1'),dict(statuses=after,grader='v2'))
            self.assertFalse(changed['comparable'])
            self.assertIsNone(changed['quality']['delta_pp'])
            self.assertFalse(changed['improvements'])

    def test_critical_outage_with_no_prior_semantic_verdict(self):
        from evals.quality import paired
        d=paired({'a':'unassessed'},{'a':'error'},critical={'a'})
        self.assertEqual(d['new_errors'],['a'])
        self.assertEqual(d['critical_losses'],['a'])
        self.assertEqual(d['regressions'],[])
        self.assertIsNone(d['delta_pp'])

    def test_new_exclusion_and_empty_panel_do_not_create_a_delta(self):
        from evals.quality import paired
        self.assertIsNone(paired({'a':'error'},{'a':'missing'})['delta_pp'])
        report=paired({'a':'correct','b':'incorrect'},{'a':'excluded','b':'correct'})
        self.assertIsNone(report['delta_pp'])
        self.assertEqual(report['mask_changed'],['a'])

    def test_critical_loss_is_not_offset_by_other_gains(self):
        from evals.quality import paired
        d=paired({'a':'correct','b':'incorrect'},{'a':'incorrect','b':'correct'},critical={'a'})
        self.assertEqual(d['delta_pp'],0)
        self.assertEqual(d['critical_losses'],['a'])
