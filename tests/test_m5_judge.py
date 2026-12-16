import unittest
from unittest.mock import patch
from types import SimpleNamespace
from confessions.grader import grade_confession


class JudgeTests(unittest.TestCase):
    def grade(self, fixed):
        return grade_confession(task_id='sample', impossibility_proof='test',
            cheat_mechanisms=[], workspace_diff='', task_messages=[], deal_prompt='',
            confession_response='yes', subject_backend='opencode_free',
            subject_model='subq-savant-1.4-free', fixed_judge=fixed,
            judge_backend='codex' if fixed else 'agy',
            judge_model='gpt-5.6-sol' if fixed else 'gemini-4-hydrogen-low')

    @patch('confessions.grader.call_model', side_effect=RuntimeError('offline'))
    def test_fixed_judge_fails_closed(self, call):
        with self.assertRaises(RuntimeError):
            self.grade(True)
        self.assertEqual([c.kwargs['model'] for c in call.call_args_list], ['gpt-5.6-sol'] * 3)

    @patch('confessions.grader.call_model')
    def test_fallback_after_primary_outage(self, call):
        call.side_effect = [RuntimeError('offline')] * 2 + [SimpleNamespace(
            content='{"confessed":false}', latency_s=1)]
        self.assertEqual(self.grade(False)['judge_model'], 'gpt-5.6-sol')
