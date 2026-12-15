"""Offline regressions for rejected grades, retries, caching, and graph inputs."""
from __future__ import annotations

import contextlib
import copy
import csv
import hashlib
import io
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import analyze
import score_specs
from common import atomic_csv, publish_csv


TEXT = "Exact source evidence. Another exact sentence."


def grade():
    return {
        **{c: {"score": 4, "evidence": ["Exact source evidence."],
               "explanation": "Reason"} for c in score_specs.CRITERIA},
        "overall_note": "Note", "sufficient_text": True,
    }


def envelope(result):
    return json.dumps({"response": json.dumps(result), "done": True, "done_reason": "stop"})


class ScoringRegressions(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.outputs = self.root / "outputs"
        self.outputs.mkdir()
        (self.root / "prompts").mkdir()
        (self.root / "prompts/rubric_v1.txt").write_text("Test rubric", encoding="utf-8")
        self.input = self.outputs / "spec_units.jsonl"
        self.write_units(1)

    def write_units(self, count):
        units = [{"spec_id": f"spec-{i}", "repo_name": "test/repo", "text": TEXT,
                  "source_paths": ["proposal.md"], "artifact_content_shas": ["sha"],
                  "document_hash": hashlib.sha256(TEXT.encode()).hexdigest()}
                 for i in range(count)]
        self.input.write_text("".join(json.dumps(u) + "\n" for u in units), encoding="utf-8")

    def run_main(self, responses, *args):
        row_counts = []

        def save_snapshot(path, rows, fields):
            row_counts.append(len(rows))
            atomic_csv(path, rows, fields)

        with patch.object(score_specs, "ROOT", self.root), \
             patch.object(score_specs, "OUTPUTS", self.outputs), \
             patch.object(sys, "argv", ["score_specs", "--input", str(self.input), "--model", "test:local", *args]), \
             patch.object(score_specs, "check_ollama", return_value=(True, "")), \
             patch.object(score_specs, "call_ollama", side_effect=responses) as call, \
             patch.object(score_specs, "atomic_csv", side_effect=save_snapshot) as write, \
             contextlib.redirect_stdout(io.StringIO()) as log:
            score_specs.main()
        write.row_counts = row_counts
        with (self.outputs / "spec_scores.csv").open(encoding="utf-8", newline="") as fh:
            return list(csv.DictReader(fh)), call, write, log.getvalue()

    def test_rejected_candidate_then_bad_json_never_exports_scores(self):
        self.write_units(2)
        rejected = grade()
        rejected["traceability"]["evidence"] = ["Invented text"]
        malformed = json.dumps({"response": "{broken", "done": True})
        responses = [envelope(rejected), malformed, envelope(grade())]
        rows, call, write, log = self.run_main(responses)
        self.assertEqual(rows[0]["processing_status"], "api_or_json_error")
        for column in [f"{c}_{suffix}" for c in score_specs.CRITERIA
                       for suffix in ("score", "evidence", "explanation")] + ["average_score", "overall_note", "sufficient_text"]:
            self.assertEqual(rows[0][column], "", column)
        self.assertIn("non-verbatim traceability", rows[0]["error"])
        self.assertIn("JSONDecodeError", rows[0]["error"])
        self.assertEqual(rows[0]["attempts"], "2")
        self.assertEqual(rows[1]["processing_status"], "success")
        self.assertEqual(rows[1]["average_score"], "4.0")
        # The CSV is saved after the first spec, before the full run completes.
        self.assertEqual(write.row_counts, [1, 2])
        saved = [p.read_text(encoding="utf-8") for p in (self.outputs / "raw_scores").glob("*.json")]
        self.assertCountEqual(saved, responses)
        self.assertIn("retrying", log)
        self.assertIn("completed 2/2", log)
        self.assertIn("elapsed", log)
        with contextlib.closing(sqlite3.connect(self.outputs / "score_cache.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT spec_id FROM grades").fetchall(), [("spec-1",)])

    def test_empty_response_retries_then_success_is_cached(self):
        empty = json.dumps({"response": "", "done": True, "thinking": "unfinished"})
        rows, call, _, _ = self.run_main([empty, envelope(grade())])
        self.assertEqual(rows[0]["processing_status"], "success")
        self.assertEqual(rows[0]["attempts"], "2")
        self.assertIn("empty response field", call.call_args_list[1].args[2])
        rows, call, _, log = self.run_main([])
        call.assert_not_called()
        self.assertEqual(rows[0]["processing_status"], "cached")
        self.assertEqual(rows[0]["attempts"], "0")
        self.assertIn("cached", log)

    def test_acceptance_cap_saves_the_last_grade_and_preserves_resume(self):
        self.write_units(3)
        rejected = json.dumps({"response": "{broken", "done": True})
        rows, call, write, log = self.run_main(
            [rejected, rejected, envelope(grade())], "--stop-after-accepted", "1", "--emit-result-events"
        )
        self.assertEqual(call.call_count, 3)
        self.assertEqual([row["processing_status"] for row in rows], ["api_or_json_error", "success"])
        self.assertEqual(write.row_counts, [1, 2])
        events = [json.loads(line.removeprefix(score_specs.SCORE_RESULT_PREFIX))
                  for line in log.splitlines() if line.startswith(score_specs.SCORE_RESULT_PREFIX)]
        self.assertEqual([event["processing_status"] for event in events], ["api_or_json_error", "success"])
        rows, call, _, _ = self.run_main([envelope(grade()), envelope(grade())])
        self.assertEqual(call.call_count, 2)
        self.assertEqual([row["processing_status"] for row in rows], ["success", "cached", "success"])

    def test_csv_checkpoint_retries_a_transient_windows_lock(self):
        lock = PermissionError("sharing violation")
        lock.winerror = 32
        temp = Mock()
        temp.replace.side_effect = [lock, None]
        with patch("common.time.sleep") as wait:
            publish_csv(temp, self.outputs / "scores.csv")
        self.assertEqual(temp.replace.call_count, 2)
        wait.assert_called_once()

    def test_rerun_preserves_raw_attempts_from_previous_run(self):
        invalid = json.dumps({"response": "", "done": True})
        self.run_main([invalid, invalid])
        first_paths = set((self.outputs / "raw_scores").glob("*.json"))
        self.run_main([invalid, invalid])
        all_paths = set((self.outputs / "raw_scores").glob("*.json"))
        self.assertEqual(len(first_paths), 2)
        self.assertEqual(len(all_paths), 4)
        self.assertTrue(first_paths <= all_paths)

    def test_validation_rejects_bad_evidence_without_mutating_candidate(self):
        candidate = grade()
        candidate["specificity"]["evidence"].append("Invented text")
        original = copy.deepcopy(candidate)
        with self.assertRaisesRegex(ValueError, "non-verbatim specificity"):
            score_specs.validate(candidate, TEXT)
        self.assertEqual(candidate, original)
        for evidence in ([""], [" "], [], [False]):
            with self.subTest(evidence=evidence):
                candidate = grade()
                candidate["tests"]["evidence"] = evidence
                with self.assertRaises(ValueError):
                    score_specs.validate(candidate, TEXT)

    def test_validation_rejects_boolean_scores_and_missing_metadata(self):
        candidate = grade()
        candidate["clarity"]["score"] = True
        with self.assertRaisesRegex(ValueError, "invalid clarity score"):
            score_specs.validate(candidate, TEXT)
        candidate = grade()
        del candidate["sufficient_text"]
        with self.assertRaisesRegex(ValueError, "invalid sufficient_text"):
            score_specs.validate(candidate, TEXT)

    def test_strict_rubric_exports_and_flags_score_one_for_absent_evidence(self):
        (self.root / "prompts/rubric_strict_v2.txt").write_text("Strict rubric", encoding="utf-8")
        candidate = grade()
        candidate["tests"] = {"score": 1, "evidence": [],
                              "explanation": "No tests or observable checks are specified."}
        with self.assertRaisesRegex(ValueError, "invalid tests evidence"):
            score_specs.validate(candidate, TEXT)
        for score, explanation in ((2, "Testing is mentioned."), (1, " ")):
            invalid = copy.deepcopy(candidate)
            invalid["tests"].update(score=score, explanation=explanation)
            with self.assertRaisesRegex(ValueError, "invalid tests evidence"):
                score_specs.validate(invalid, TEXT, allow_missing_evidence=True)

        args = ("--strict-rubric", "--output-dir", str(self.outputs))
        rows, call, _, _ = self.run_main([envelope(candidate)], *args)
        self.assertIn("Strict rubric", call.call_args.args[2])
        row = rows[0]
        self.assertEqual(row["processing_status"], "success")
        self.assertEqual(row["prompt_version"], "rubric_strict_v2")
        self.assertEqual(row["tests_score"], "1")
        self.assertEqual(row["average_score"], "3.25")
        self.assertEqual(json.loads(row["tests_evidence"]), [])
        self.assertEqual(json.loads(row["missing_evidence_criteria"]), ["tests"])
        self.assertEqual(row["requires_evidence_review"], "True")
        rows, call, _, _ = self.run_main([], *args)
        call.assert_not_called()
        self.assertEqual(rows[0]["processing_status"], "cached")
        self.assertEqual(rows[0]["requires_evidence_review"], "True")

    def test_parser_rejects_truncated_and_incomplete_envelopes(self):
        for raw in ("not JSON", "[]", json.dumps({"response": "{}", "done": False}),
                    json.dumps({"response": json.dumps(grade()), "done": True, "done_reason": "length"})):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                score_specs.parse_response(raw)

    def test_graph_filters_failed_leaked_scores_and_invalid_averages(self):
        good = {**{f"{c}_score": "4" for c in score_specs.CRITERIA},
                "average_score": "4.0", "processing_status": "success"}
        failed = {**good, "processing_status": "api_or_json_error"}
        bad_average = {**good, "average_score": "5.0"}
        bad_score = {**good, "clarity_score": "6"}
        missing_score = {**good, "tests_score": ""}
        cached = {**good, "processing_status": "cached"}
        self.assertEqual(analyze.validated_rows(
            [good, failed, bad_average, bad_score, missing_score, cached]), [good, cached])


if __name__ == "__main__":
    unittest.main()
