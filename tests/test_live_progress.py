"""Exercise Ollama streaming without loading a model or touching project outputs."""
from __future__ import annotations

import io
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import score_specs


def encoded_stream(chunks):
    return b"".join(json.dumps(chunk, ensure_ascii=False).encode("utf-8") + b"\n" for chunk in chunks)


class LiveProgressTests(unittest.TestCase):
    def call(self, response, raw_path, callback=None, interval=10):
        with patch.object(score_specs.urllib.request, "urlopen", return_value=response) as request:
            raw = score_specs.call_ollama(
                "http://localhost:11434", "test:local", "Rubric", "Complete source text",
                32768, 6000, 600, on_progress=callback,
                progress_interval=interval, raw_stream_path=raw_path,
            )
        return raw, request

    def test_stream_preserves_text_metadata_and_original_bytes(self):
        grade = {**{c: {"score": 4, "evidence": ["Complete source text"],
                       "explanation": "Reason"} for c in score_specs.CRITERIA},
                 "overall_note": "Unicode: café", "sufficient_text": True}
        answer = json.dumps(grade, ensure_ascii=False)
        chunks = [
            {"model": "test:local", "thinking": "Private reasoning ", "done": False},
            {"thinking": "continues.", "response": "", "done": False},
            {"response": answer[:70], "done": False},
            {"response": answer[70:], "done": False},
            {"model": "test:local", "response": "", "done": True, "done_reason": "stop",
             "total_duration": 1200000000, "eval_count": 150, "prompt_eval_count": 75},
        ]
        stream = encoded_stream(chunks)
        messages = []
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "attempt.jsonl"
            raw, request = self.call(io.BytesIO(stream), path, messages.append)
            self.assertEqual(path.read_bytes(), stream)
        assembled = json.loads(raw)
        self.assertEqual(assembled["response"], answer)
        self.assertEqual(assembled["thinking"], "Private reasoning continues.")
        self.assertEqual(assembled["eval_count"], 150)
        self.assertEqual(assembled["total_duration"], 1200000000)
        score_specs.validate(score_specs.parse_response(raw), "Complete source text")
        payload = json.loads(request.call_args.args[0].data)
        self.assertIs(payload["stream"], True)
        self.assertEqual(payload["format"], score_specs.SCHEMA)
        self.assertEqual(payload["options"]["num_ctx"], 32768)
        self.assertEqual(payload["prompt"], "Rubric\nSPECIFICATION START\nComplete source text\nSPECIFICATION END")
        self.assertTrue(any("waiting for Ollama" in m for m in messages))
        self.assertTrue(any(m.startswith("thinking;") for m in messages))
        self.assertTrue(any(m.startswith("generating answer;") for m in messages))
        self.assertFalse(any("Private reasoning" in m for m in messages))
        self.assertFalse(any("%" in m for m in messages))

    def test_heartbeat_appears_before_any_response_bytes_arrive(self):
        heartbeat_seen = threading.Event()
        messages = []

        def report(message):
            messages.append(message)
            if len(messages) >= 2:
                heartbeat_seen.set()

        class DelayedResponse:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def __iter__(self):
                # Release the response only after a timer-driven update, not a token.
                if not heartbeat_seen.wait(2):
                    raise AssertionError("No heartbeat while waiting for Ollama")
                yield encoded_stream([{"response": "{}", "done": True, "done_reason": "stop"}])

        with tempfile.TemporaryDirectory() as tmp:
            raw, _ = self.call(DelayedResponse(), Path(tmp) / "attempt.jsonl", report, interval=0.01)
        self.assertTrue(heartbeat_seen.is_set())
        self.assertTrue(all("waiting for Ollama" in m for m in messages[:2]))
        self.assertEqual(json.loads(raw)["response"], "{}")

    def test_invalid_chunk_is_preserved_before_parse_failure(self):
        stream = encoded_stream([{"thinking": "Some text", "done": False}]) + b"{invalid\n"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "attempt.jsonl"
            with self.assertRaises(json.JSONDecodeError):
                self.call(io.BytesIO(stream), path)
            self.assertEqual(path.read_bytes(), stream)

    def test_incomplete_stream_remains_a_failure(self):
        stream = encoded_stream([{"response": "{}", "done": False}])
        with tempfile.TemporaryDirectory() as tmp:
            raw, _ = self.call(io.BytesIO(stream), Path(tmp) / "attempt.jsonl")
        with self.assertRaisesRegex(ValueError, "incomplete response"):
            score_specs.parse_response(raw)

    def test_length_limit_is_preserved_for_existing_validation(self):
        stream = encoded_stream([{"response": "{}", "done": True, "done_reason": "length"}])
        with tempfile.TemporaryDirectory() as tmp:
            raw, _ = self.call(io.BytesIO(stream), Path(tmp) / "attempt.jsonl")
        with self.assertRaisesRegex(ValueError, "token limit"):
            score_specs.parse_response(raw)

    def test_error_chunk_is_preserved(self):
        stream = encoded_stream([{"error": "model failed"}])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "attempt.jsonl"
            with self.assertRaisesRegex(ValueError, "model failed"):
                self.call(io.BytesIO(stream), path)
            self.assertEqual(path.read_bytes(), stream)


if __name__ == "__main__":
    unittest.main()
