"""Regression checks for follow-up counting and resumable cohort grading."""

from importlib.util import find_spec
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
if not find_spec("duckdb"):
    raise unittest.SkipTest("Install requirements-final-pass.txt to test the final pass")

from final_pass_cohort import reusable_grades
from final_pass_followups import inferred_anchor
from rq1_github import utc
from run_final_pass import FinalPass


class FinalPassTests(unittest.TestCase):
    def setUp(self):
        self.job = FinalPass.__new__(FinalPass)
        self.job.cutoff = utc("2026-12-14T12:00:00Z")
        self.job.prior = {}
        self.job.anchor_reviews = {}
        self.job.fix_reviews = {}
        self.job.window_reviews = {}
        self.job.model_votes = {}
        self.scan = {
            "implementation_landed_sha": "a" * 40,
            "pinned_branch_head": "b" * 40,
            "implementation_status": "reviewed",
            "followup_status": "no_candidates_in_screen",
            "window_elapsed_at_cutoff": True,
            "pr_inventory_complete": True,
            "candidate_rows": [],
        }
        self.job.scans = {"spec": self.scan}

    def test_scoped_zero_requires_review(self):
        self.assertIsNone(self.job.results("spec")[3])
        self.job.window_reviews[("spec", "a" * 40, "b" * 40)] = {"reason": "Inspected the scope"}
        self.assertEqual(self.job.results("spec")[3], 0)
        self.scan["unmatched_pr_numbers"] = [42]
        self.assertIsNone(self.job.results("spec")[3])

    def test_likely_fix_is_pending_until_reviewed(self):
        anchor, sha = "a" * 40, "c" * 40
        self.scan["candidate_rows"] = [{"candidate_sha": sha, "verified_candidate_pr_number": 7}]
        self.job.model_votes["spec"] = {sha: {"implementation_sha": anchor, "proposal": "confirmed"}}
        self.assertEqual(self.job.results("spec")[-1], "likely_fix_needs_review")
        self.job.fix_reviews[("spec", anchor, sha)] = {"decision": "confirmed"}
        self.assertEqual(self.job.results("spec")[2], ["pr:7"])
        self.scan["implementation_status"] = "inferred"
        self.assertEqual(self.job.results("spec")[2], [])

    def test_stale_model_vote_does_not_follow_new_anchor(self):
        sha = "c" * 40
        self.scan["candidate_rows"] = [{"candidate_sha": sha, "verified_candidate_pr_number": None}]
        self.job.model_votes["spec"] = {sha: {"implementation_sha": "f" * 40, "proposal": "confirmed"}}
        self.assertEqual(self.job.results("spec")[-1], "outcome_unresolved")

    def test_prior_strict_reuse_requires_identical_hash(self):
        row = {"spec_id": "spec", "document_hash": "same", "processing_status": "success",
               "clarity_score": "4", "specificity_score": "4", "traceability_score": "4", "tests_score": "4"}
        with patch("final_pass_cohort.read_csv", return_value=[row]):
            self.assertIn("spec", reusable_grades([row])[0])
            self.assertEqual(reusable_grades([row | {"document_hash": "different"}])[0], {})

    def test_competing_landings_do_not_become_confirmed(self):
        base = {"anchor_signal": "task_path_cochange", "artifact_rename": False,
                "matched_task_paths": ["app.py"], "subject": "Add report export", "branch": "main"}
        same = base | {"integration_sha": "a" * 40}
        other = base | {"integration_sha": "b" * 40}
        self.assertIsNone(inferred_anchor([same, other], "main", "openspec/changes/report-export"))
        self.assertEqual(inferred_anchor([same], "main", "openspec/changes/report-export"), same)
