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
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import score_specs
from evidence import EvidenceMatcher


SOURCE = "Users can open the settings dialog and select their preferred language before saving changes to the shared workspace configuration."
APPROXIMATE = "users can open the settings dialog and select their default language before saving changes to the shared workspace configuration"


def grade(excerpt):
    return {**{c: {"score": 4, "evidence": [excerpt], "explanation": "Reason"}
               for c in score_specs.CRITERIA}, "overall_note": "Note", "sufficient_text": True}


class SpeedModeTests(unittest.TestCase):
    def test_formatting_changes_get_real_source_excerpt_and_review_flag(self):
        excerpt = SOURCE.upper().replace("settings dialog", "settings  dialog")
        candidate = grade(excerpt)
        original = copy.deepcopy(candidate)
        with self.assertRaises(ValueError):
            score_specs.validate(candidate, SOURCE)
        reports = score_specs.validate(candidate, SOURCE, "approximate")
        for matches in reports.values():
            self.assertEqual(matches[0]["match_type"], "normalized")
            self.assertTrue(matches[0]["requires_review"])
            self.assertIn(matches[0]["source_excerpt"], SOURCE)
            self.assertEqual(matches[0]["model_excerpt"], excerpt)
        self.assertEqual(candidate, original)

    def test_close_wording_is_labeled_approximate_not_exact(self):
        match = EvidenceMatcher(SOURCE).match(APPROXIMATE)
        self.assertIsNotNone(match)
        self.assertEqual(match["match_type"], "approximate")
        self.assertGreaterEqual(match["text_similarity"], 0.9)
        self.assertTrue(match["requires_review"])
        self.assertIn(match["source_excerpt"], SOURCE)
        self.assertNotEqual(match["source_excerpt"], APPROXIMATE)

    def test_invented_or_short_unsupported_evidence_still_fails(self):
        for excerpt in ("The database encrypts every user record with a rotating private key.",
                        "WORKSPACE", "", "   "):
            with self.subTest(excerpt=excerpt), self.assertRaises(ValueError):
                score_specs.validate(grade(excerpt), SOURCE, "approximate")

    def test_exact_evidence_needs_no_approximate_review(self):
        reports = score_specs.validate(grade(SOURCE), SOURCE, "approximate")
        self.assertTrue(all(not match["requires_review"] for matches in reports.values() for match in matches))

    def test_no_thinking_is_sent_to_ollama(self):
        body = (json.dumps({"response": "{}", "done": True, "done_reason": "stop"}) + "\n").encode()
        with patch.object(score_specs.urllib.request, "urlopen", return_value=io.BytesIO(body)) as call:
            score_specs.call_ollama("http://localhost:11434", "test:local", "rubric", SOURCE,
                                    32768, 3000, 600, think=False)
        payload = json.loads(call.call_args.args[0].data)
        self.assertIs(payload["think"], False)
        self.assertEqual(payload["options"]["num_predict"], 3000)
        self.assertIn(SOURCE, payload["prompt"])

    def test_modes_get_separate_output_folders(self):
        base = Path("outputs")
        self.assertEqual(score_specs.run_output_dir(base, False, "strict"), base)
        self.assertEqual(score_specs.run_output_dir(base, True, "strict"), base / "no_thinking")
        self.assertEqual(score_specs.run_output_dir(base, False, "approximate"), base / "approximate")
        self.assertEqual(score_specs.run_output_dir(base, True, "approximate"), base / "no_thinking_approximate")

    def test_mode_run_preserves_baseline_and_caches_original_and_matched_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); out = root / "outputs";out.mkdir()
            (root / "prompts").mkdir()
            (root / "prompts/rubric_v1.txt").write_text("Original rubric", encoding="utf-8")
            (out / "score_cache.sqlite3").write_bytes(b"baseline cache sentinel")
            (out / "spec_scores.csv").write_text("baseline CSV", encoding="utf-8")
            unit = {"spec_id": "spec-1", "repo_name": "test/repo", "text": SOURCE,
                    "document_hash": hashlib.sha256(SOURCE.encode()).hexdigest()}
            input_path = out / "spec_units.jsonl"
            input_path.write_text(json.dumps(unit)+"\n", encoding="utf-8")
            raw = json.dumps({"model": "test:local", "done": True, "done_reason": "stop",
                              "response": json.dumps(grade(APPROXIMATE))})
            argv = ["score_specs", "--input", str(input_path), "--model", "test:local",
                    "--no-thinking", "--evidence-mode", "approximate", "--num-predict", "3000"]
            with patch.object(score_specs, "ROOT", root), patch.object(score_specs, "OUTPUTS", out), \
                 patch.object(sys, "argv", argv), \
                 patch.object(score_specs, "check_ollama", return_value=(True,"")), \
                 patch.object(score_specs, "call_ollama", return_value=raw) as call, \
                 contextlib.redirect_stdout(io.StringIO()):
                score_specs.main()
                self.assertIs(call.call_args.kwargs["think"], False)
                mode_out = out / "no_thinking_approximate"
                with (mode_out / "spec_scores.csv").open(encoding="utf-8", newline="") as f:
                    row = next(csv.DictReader(f))
                self.assertEqual(row["processing_status"], "success")
                self.assertEqual(row["requires_evidence_review"], "True")
                self.assertEqual(row["prompt_version"], "rubric_v1_approximate_v1")
                self.assertEqual(row["thinking_mode"], "off")
                self.assertEqual(row["evidence_mode"], "approximate")
                self.assertEqual(json.loads(row["clarity_model_evidence"]), [APPROXIMATE])
                self.assertIn(json.loads(row["clarity_evidence"])[0], SOURCE)
                with contextlib.closing(sqlite3.connect(mode_out / "score_cache.sqlite3")) as db:
                    stored = json.loads(db.execute("SELECT result_json FROM grades").fetchone()[0])
                self.assertEqual(stored["clarity"]["evidence"], [APPROXIMATE])
                call.reset_mock()
                score_specs.main()
                call.assert_not_called()
                with (mode_out / "spec_scores.csv").open(encoding="utf-8", newline="") as f:
                    self.assertEqual(next(csv.DictReader(f))["processing_status"], "cached")
            self.assertEqual((out / "score_cache.sqlite3").read_bytes(), b"baseline cache sentinel")
            self.assertEqual((out / "spec_scores.csv").read_text(encoding="utf-8"), "baseline CSV")
            self.assertEqual((root / "prompts/rubric_v1.txt").read_text(encoding="utf-8"), "Original rubric")


if __name__ == "__main__":
    unittest.main()
