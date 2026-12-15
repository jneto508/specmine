#!/usr/bin/env python3
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import sqlite3
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from common import OUTPUTS, ROOT, atomic_csv, read_units
from evidence import EvidenceMatcher

PROMPT_VERSION = "rubric_v1"
SCORE_RESULT_PREFIX = "SPECMINE_SCORE_ROW "
CRITERIA = ("clarity", "specificity", "traceability", "tests")
SCHEMA = {"type":"object","properties":{
    **{c:{"type":"object","properties":{"score":{"type":"integer","minimum":1,"maximum":5},"evidence":{"type":"array","items":{"type":"string"},"maxItems":2},"explanation":{"type":"string"}},"required":["score","evidence","explanation"]} for c in CRITERIA},
    "overall_note":{"type":"string"}, "sufficient_text":{"type":"boolean"}},
    "required":[*CRITERIA,"overall_note","sufficient_text"]}


def check_ollama(url: str, model: str, timeout: int) -> tuple[bool, str]:
    try:
        with urllib.request.urlopen(url.rstrip("/")+"/api/tags", timeout=min(timeout, 10)) as resp:
            data=json.loads(resp.read())
        names={m.get("name") for m in data.get("models",[])} | {m.get("model") for m in data.get("models",[])}
        if model not in names:
            return False, f"Model {model!r} is not installed. Run explicitly if desired: ollama pull {model}"
        return True, ""
    except Exception as exc:
        return False, f"Ollama API unavailable at {url}: {type(exc).__name__}: {exc}. Start the Ollama application or run 'ollama serve'."


class InferenceProgress:
    """Report activity without exposing model text or inventing a completion percentage."""

    def __init__(self, callback=None, interval: float = 10):
        self.callback = callback
        self.interval = interval
        self.started = time.monotonic()
        self.phase = "waiting for Ollama (model loading / input processing)"
        self.thinking_chars = 0
        self.answer_chars = 0
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.worker = None

    def report(self):
        if self.callback is None:
            return
        with self.lock:
            message = (
                f"{self.phase}; attempt time {time.monotonic()-self.started:.1f}s; "
                f"thinking received {self.thinking_chars:,} chars; "
                f"answer received {self.answer_chars:,} chars"
            )
        self.callback(message)

    def heartbeat(self):
        while not self.stop.wait(self.interval):
            self.report()

    def update(self, thinking: str, answer: str):
        with self.lock:
            self.thinking_chars += len(thinking)
            self.answer_chars += len(answer)
            phase = "generating answer" if answer else "thinking" if thinking else self.phase
            changed = phase != self.phase
            self.phase = phase
        if changed:
            self.report()

    def __enter__(self):
        self.report()
        if self.callback is not None:
            self.worker = threading.Thread(target=self.heartbeat, daemon=True)
            self.worker.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        if self.worker is not None:
            self.worker.join()


def call_ollama(url: str, model: str, prompt: str, text: str, num_ctx: int,
                num_predict: int, timeout: int, seed: int = 42, *,
                on_progress=None, progress_interval: float = 10,
                raw_stream_path: Path | None = None, think: bool | None = None) -> str:
    payload = {"model":model,"prompt":prompt+"\nSPECIFICATION START\n"+text+"\nSPECIFICATION END",
               "stream":True,"format":SCHEMA,"options":{"temperature":0,"num_ctx":num_ctx,"num_predict":num_predict,"seed":seed}}
    if think is not None:
        payload["think"] = think
    req = urllib.request.Request(url.rstrip("/")+"/api/generate", data=json.dumps(payload).encode(), headers={"Content-Type":"application/json"})
    envelope, answers, thoughts = {}, [], []
    with contextlib.ExitStack() as stack:
        stream_file = stack.enter_context(raw_stream_path.open("xb")) if raw_stream_path else None
        progress = stack.enter_context(InferenceProgress(on_progress, progress_interval))
        resp = stack.enter_context(urllib.request.urlopen(req, timeout=timeout))
        for line in resp:
            # Preserve exact streamed bytes, including invalid and partial chunks.
            if stream_file is not None:
                stream_file.write(line)
                stream_file.flush()
            if not line.strip():
                continue
            chunk = json.loads(line)
            if not isinstance(chunk, dict):
                raise ValueError("Ollama stream chunk must be an object")
            if chunk.get("error"):
                raise ValueError(f"Ollama error: {chunk['error']}")
            answer, thinking = chunk.get("response", ""), chunk.get("thinking", "")
            if not isinstance(answer, str) or not isinstance(thinking, str):
                raise ValueError("Invalid response or thinking field in Ollama stream")
            answers.append(answer)
            thoughts.append(thinking)
            envelope.update(chunk)
            progress.update(thinking, answer)
            if chunk.get("done") is True:
                break
    # The assembled envelope retains final timing/token metadata. The JSONL sidecar
    # is the untouched source stream; the JSON envelope supports existing audits.
    envelope["response"] = "".join(answers)
    if any(thoughts):
        envelope["thinking"] = "".join(thoughts)
    return json.dumps(envelope, ensure_ascii=False)


def parse_response(raw: str) -> dict:
    envelope = json.loads(raw)
    if not isinstance(envelope, dict):
        raise ValueError("Ollama envelope must be an object")
    if envelope.get("error"):
        raise ValueError(f"Ollama error: {envelope['error']}")
    if envelope.get("done") is not True:
        raise ValueError("Ollama returned an incomplete response")
    if envelope.get("done_reason") == "length":
        raise ValueError("Generation hit its token limit; increase --num-predict deliberately")
    response = envelope.get("response")
    if not isinstance(response, str) or not response.strip():
        raise ValueError("Ollama returned an empty response field; see the saved envelope")
    return json.loads(response)


def validate(result: dict, source_text: str, evidence_mode: str = "strict",
             *, allow_missing_evidence: bool = False) -> dict:
    if evidence_mode not in ("strict", "approximate"):
        raise ValueError("Unknown evidence validation mode")
    if not isinstance(result, dict):
        raise ValueError("Grade must be a JSON object")
    matcher = EvidenceMatcher(source_text) if evidence_mode == "approximate" else None
    reports = {}
    for c in CRITERIA:
        block = result.get(c)
        if not isinstance(block, dict): raise ValueError(f"missing or invalid {c} block")
        score = block.get("score")
        if type(score) is not int or not 1 <= score <= 5: raise ValueError(f"invalid {c} score")
        evidence = block.get("evidence")
        explanation = block.get("explanation")
        if not isinstance(explanation, str): raise ValueError(f"invalid {c} explanation")
        if not isinstance(evidence, list) or len(evidence) > 2:
            raise ValueError(f"invalid {c} evidence")
        if not evidence and not (allow_missing_evidence and score == 1 and explanation.strip()):
            raise ValueError(f"invalid {c} evidence")
        reports[c] = []
        # Reject invalid excerpts without mutating the candidate or relaxing validation.
        for index, excerpt in enumerate(evidence, 1):
            if not isinstance(excerpt, str) or not excerpt.strip():
                raise ValueError(f"invalid {c} evidence excerpt {index}")
            if excerpt in source_text:
                match = EvidenceMatcher.record(excerpt, excerpt, "exact", 1.0)
            else:
                match = matcher.match(excerpt) if matcher else None
            if match is None:
                raise ValueError(f"non-verbatim {c} evidence excerpt {index}")
            reports[c].append(match)
    if not isinstance(result.get("overall_note"), str): raise ValueError("invalid overall_note")
    if type(result.get("sufficient_text")) is not bool: raise ValueError("invalid sufficient_text")
    return reports


def calibration_context(profile: dict, unit: dict) -> tuple[str, int]:
    examples = []
    for case in profile["cases"]:
        same_change = (case["repo_name"], case["change_dir"]) == (
            unit["repo_name"], unit["change_dir"]
        )
        if case["spec_id"] == unit["spec_id"] or same_change:
            continue
        ratings = [
            f"{criterion}: "
            + "/".join(str(review["criteria"][criterion]["score"]) for review in case["ratings"])
            for criterion in CRITERIA
        ]
        examples.append(
            f"Example {case['workbook_row']} ({len(case['ratings'])} human reviewers). "
            + ", ".join(ratings) + ". " + case["observations"]
        )
    if not examples:
        return "", 0
    guidance = (
        "\n\nHUMAN RUBRIC CALIBRATION\n"
        "These examples show how human reviewers applied the four criteria to earlier changes. "
        "Each slash-separated list gives individual ratings on the 1–5 scale. "
        "Differences between reviewers are real and should inform how you interpret the anchors. "
        "Grade the current specification independently. Use only passages from the current "
        "specification as evidence. Award 5 only if the current text meets the full anchor. "
        "Evaluate tests separately from implementation detail. Generic test instructions or a "
        "mention of tests leave gaps when methods, expected outcomes, or relevant edge cases "
        "are unspecified. Penalize missing operational details or hard-to-follow repetition "
        "only on the relevant criteria.\n"
    )
    return guidance + "\n".join(examples) + "\nEND HUMAN RUBRIC CALIBRATION", len(examples)


def run_output_dir(base: Path, no_thinking: bool, evidence_mode: str,
                   human_calibration: bool = False, strict_rubric: bool = False) -> Path:
    parts = []
    if no_thinking:
        parts.append("no_thinking")
    if evidence_mode == "approximate":
        parts.append("approximate")
    if human_calibration:
        parts.append("human_calibrated")
    if strict_rubric:
        parts.append("strict_rubric")
    return base / "_".join(parts) if parts else base


def main() -> None:
    ap = argparse.ArgumentParser(description="Resumable local-Ollama rubric grader")
    ap.add_argument("--input", type=Path, default=OUTPUTS/"spec_units.jsonl")
    ap.add_argument("--limit", type=int); ap.add_argument("--force", action="store_true")
    ap.add_argument("--stop-after-accepted", type=int, help="Stop after this many accepted or cached grades")
    ap.add_argument("--emit-result-events", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--cached-only", action="store_true", help="Export cached successes without running uncached specifications")
    ap.add_argument("--model", default=os.getenv("OLLAMA_MODEL", "gemma4:12b"))
    ap.add_argument("--url", default=os.getenv("OLLAMA_URL", "http://localhost:11434"))
    ap.add_argument("--num-ctx", type=int, default=int(os.getenv("OLLAMA_NUM_CTX", "32768")))
    ap.add_argument("--num-predict", type=int, default=int(os.getenv("OLLAMA_NUM_PREDICT", "3000")))
    ap.add_argument("--max-input-chars", type=int, default=int(os.getenv("MAX_INPUT_CHARS", "100000")))
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--seed", type=int, default=42, help="Seed for the first inference attempt")
    ap.add_argument("--progress-interval", type=float, default=10,
                    help="Seconds between live activity updates (default: 10)")
    ap.add_argument("--no-thinking", action="store_true", help="Disable model thinking; use separate outputs/cache")
    ap.add_argument("--evidence-mode", choices=("strict", "approximate"), default="strict")
    ap.add_argument("--human-calibration", action="store_true",
                    help="Use the group's hand ratings to calibrate the rubric")
    ap.add_argument("--strict-rubric", action="store_true",
                    help="Use stricter score anchors and allow explained absence for a score of 1")
    ap.add_argument("--output-dir", type=Path, help="Override the mode-specific output folder")
    args = ap.parse_args()
    if args.stop_after_accepted is not None and args.stop_after_accepted < 1:
        ap.error("--stop-after-accepted must be positive")
    if args.progress_interval <= 0 or not args.progress_interval < float("inf"):
        ap.error("--progress-interval must be a finite positive number")
    prompt_version = "rubric_strict_v2" if args.strict_rubric else PROMPT_VERSION
    prompt = (ROOT / "prompts" / f"{prompt_version}.txt").read_text(encoding="utf-8")
    if args.evidence_mode == "approximate":
        prompt_version += "_approximate_v1"
        prompt += (
            "\nEVIDENCE MODE OVERRIDE: Minor formatting differences and close wording "
            "are acceptable when an excerpt can be matched to one contiguous source passage. "
            "Prefer short exact excerpts when possible. Do not combine distant passages, "
            "invent facts, or substitute broad summaries for evidence. "
            "Give one concise sentence of explanation per criterion."
        )
    calibration = None
    if args.human_calibration:
        profile_path = ROOT / "research" / "human_calibration_v1.json"
        calibration = json.loads(profile_path.read_text(encoding="utf-8"))
        prompt_version += "_human_v1"
    output_dir = args.output_dir or run_output_dir(
        OUTPUTS, args.no_thinking, args.evidence_mode, args.human_calibration, args.strict_rubric
    )
    output_dir.mkdir(parents=True,exist_ok=True); raw_dir=output_dir/"raw_scores"; raw_dir.mkdir(exist_ok=True)
    db=sqlite3.connect(output_dir/"score_cache.sqlite3")
    db.execute("CREATE TABLE IF NOT EXISTS grades (cache_key TEXT PRIMARY KEY, spec_id TEXT, document_hash TEXT, model TEXT, prompt_version TEXT, status TEXT, result_json TEXT, raw_response TEXT, error TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP)")
    units=list(read_units(args.input)); units=units[:args.limit] if args.limit is not None else units
    ollama_ok, ollama_error=(True,"") if args.cached_only else check_ollama(args.url,args.model,args.timeout)
    fields=["spec_id","repo_name","change_dir","source_paths","artifact_content_shas",*[x for c in CRITERIA for x in (f"{c}_score",f"{c}_evidence",f"{c}_explanation")],"average_score","overall_note","sufficient_text","model","prompt_version","document_hash","processing_status","error","processing_seconds","attempts","bundle_n_bytes","bundle_n_words","bundle_n_headings","bundle_n_checkboxes","bundle_has_acceptance_criteria","bundle_has_requirements","bundle_has_edge_cases","bundle_n_clarification_markers"]
    fields += ["thinking_mode","evidence_mode","requires_evidence_review","requested_num_ctx","requested_num_predict"]
    fields += [x for c in CRITERIA for x in (c+"_model_evidence",c+"_evidence_matches")]
    if calibration is not None:
        fields += ["human_calibration_version", "human_calibration_examples"]
    if args.strict_rubric:
        fields += ["missing_evidence_criteria"]
    rows=[]; run_started=time.monotonic(); run_id=uuid.uuid4().hex
    accepted_count = 0
    log_lock=threading.Lock()
    print(f"Starting {len(units)} specifications with {args.model}; live updates every {args.progress_interval:g}s.", flush=True)
    print(f"Thinking: {'off' if args.no_thinking else 'model default'}; evidence: {args.evidence_mode}; output: {output_dir}", flush=True)
    for position, u in enumerate(units, 1):
        started=time.monotonic(); attempts=0

        def log(message):
            with log_lock:
                print(f"[{position}/{len(units)}; elapsed {time.monotonic()-run_started:.1f}s] {u['spec_id']}: {message}", flush=True)

        log(f"begins ({u['repo_name']}; {u.get('change_dir', '')}; {args.model})")
        unit_prompt, example_count = prompt, 0
        if calibration is not None:
            context, example_count = calibration_context(calibration, u)
            unit_prompt += context
        prompt_hash = hashlib.sha256(unit_prompt.encode()).hexdigest()
        key_text=f"{u['spec_id']}\0{u['document_hash']}\0{args.model}\0{prompt_version}\0{prompt_hash}"
        if args.no_thinking or args.evidence_mode != "strict":
            key_text += f"\0thinking={'off' if args.no_thinking else 'default'}\0evidence={args.evidence_mode}"
        key=hashlib.sha256(key_text.encode()).hexdigest()
        cached=db.execute("SELECT status,result_json,error FROM grades WHERE cache_key=?",(key,)).fetchone()
        status="pending"; result=None; error=""; match_reports={}
        if cached and not args.force and cached[0]=="success":
            try:
                candidate = json.loads(cached[1])
                match_reports = validate(
                    candidate, u["text"], args.evidence_mode,
                    allow_missing_evidence=args.strict_rubric,
                )
                status="cached"; result=candidate
            except ValueError as exc:
                log(f"cached grade failed validation: {exc}; treating as uncached")
        if status=="cached": pass
        elif args.cached_only: status="not_cached"; error="No validated cache entry; inference skipped by --cached-only"
        elif not u.get("text","").strip(): status="empty_document"; error="Specification bundle is empty"
        elif len(u["text"])>args.max_input_chars: status="context_limit_exceeded"; error=f"{len(u['text'])} chars exceeds configured {args.max_input_chars}; not truncated"
        elif not ollama_ok: status="ollama_unavailable"; error=ollama_error
        else:
            try:
                attempt_errors=[]
                for attempt in (1,2):
                    attempts=attempt
                    evidence_instruction=("Every evidence string must be copied exactly and contiguously from the specification."
                                          if args.evidence_mode=="strict" else "Every excerpt must closely match one contiguous source passage. Minor wording/formatting differences are allowed; broad paraphrases are not supported.")
                    if args.strict_rubric:
                        evidence_instruction += (
                            " Use an empty evidence list only for a score of 1 when no "
                            "usable excerpt exists, and explain what is missing."
                        )
                    attempt_prompt=unit_prompt if attempt==1 else unit_prompt+"\nCORRECTION: The previous attempt failed: "+attempt_errors[-1]+"\nReturn the complete JSON matching the schema. "+evidence_instruction+" Prefer short complete task-list lines or sentences."
                    log(f"attempt {attempt}/2 begins")
                    try:
                        raw_path=raw_dir/f"{u['spec_id']}_{key[:12]}_{run_id}_attempt{attempt}.json"
                        raw=call_ollama(args.url,args.model,attempt_prompt,u["text"],args.num_ctx,args.num_predict,args.timeout,seed=args.seed+attempt-1,
                                        on_progress=log,progress_interval=args.progress_interval,
                                        raw_stream_path=raw_path.with_suffix(".jsonl"),think=False if args.no_thinking else None)
                        # A unique run ID preserves earlier attempts when a failed spec is rerun.
                        raw_path.write_text(raw,encoding="utf-8")
                        log(f"response received; validating JSON, scores, and {args.evidence_mode} evidence")
                        candidate=parse_response(raw)
                        match_reports = validate(
                            candidate, u["text"], args.evidence_mode,
                            allow_missing_evidence=args.strict_rubric,
                        )
                        result=candidate
                        break
                    except (ValueError, urllib.error.URLError, TimeoutError) as exc:
                        attempt_errors.append(f"attempt {attempt}: {type(exc).__name__}: {exc}")
                        log(attempt_errors[-1]+("; retrying" if attempt==1 else "; failed"))
                if result is None: raise ValueError("; ".join(attempt_errors))
                status="success"
                db.execute("INSERT OR REPLACE INTO grades(cache_key,spec_id,document_hash,model,prompt_version,status,result_json,raw_response,error) VALUES(?,?,?,?,?,?,?,?,?)",(key,u['spec_id'],u['document_hash'],args.model,prompt_version,"success",json.dumps(result),raw,"")); db.commit()
            except Exception as exc:
                result=None
                status="api_or_json_error"; error=f"{type(exc).__name__}: {exc}"
        row={k:u.get(k) for k in ("spec_id","repo_name","change_dir","source_paths","artifact_content_shas","document_hash","bundle_n_bytes","bundle_n_words","bundle_n_headings","bundle_n_checkboxes","bundle_has_acceptance_criteria","bundle_has_requirements","bundle_has_edge_cases","bundle_n_clarification_markers")}
        row.update({"model":args.model,"prompt_version":prompt_version,"processing_status":status,"error":error,"processing_seconds":round(time.monotonic()-started,3),"attempts":attempts,
                    "thinking_mode":"off" if args.no_thinking else "default","evidence_mode":args.evidence_mode,
                    "requested_num_ctx":args.num_ctx,"requested_num_predict":args.num_predict})
        row["source_paths"]=json.dumps(row["source_paths"]); row["artifact_content_shas"]=json.dumps(row["artifact_content_shas"])
        if calibration is not None:
            row.update(human_calibration_version=calibration["version"],
                       human_calibration_examples=example_count)
        if status in ("success","cached") and result is not None:
            scores=[]
            for c in CRITERIA:
                row[f"{c}_score"]=result[c]["score"]; scores.append(result[c]["score"])
                row[f"{c}_evidence"]=json.dumps([m["source_excerpt"] for m in match_reports[c]],ensure_ascii=False); row[f"{c}_explanation"]=result[c]["explanation"]
                row[c+"_model_evidence"]=json.dumps(result[c]["evidence"],ensure_ascii=False)
                row[c+"_evidence_matches"]=json.dumps(match_reports[c],ensure_ascii=False)
            row["average_score"]=round(sum(scores)/len(scores),3); row["overall_note"]=result["overall_note"]; row["sufficient_text"]=result["sufficient_text"]
            missing_evidence = [criterion for criterion, matches in match_reports.items() if not matches]
            if args.strict_rubric:
                row["missing_evidence_criteria"] = json.dumps(missing_evidence)
            row["requires_evidence_review"] = bool(missing_evidence) or any(
                match["requires_review"] for matches in match_reports.values() for match in matches
            )
        rows.append(row)
        atomic_csv(output_dir/"spec_scores.csv",rows,fields)
        if args.emit_result_events:
            print(SCORE_RESULT_PREFIX + json.dumps(row), flush=True)
        detail=(f"; {', '.join(c+'='+str(row[c+'_score']) for c in CRITERIA)}; average {row['average_score']:.2f}"
                if status in ("success","cached") else f"; {error}")
        if row.get("requires_evidence_review"):
            detail += "; evidence requires review"
        log(f"{status}; completed {position}/{len(units)} ({position/len(units):.0%}); spec time {row['processing_seconds']:.1f}s"+detail)
        accepted_count += status in {"success", "cached"}
        if args.stop_after_accepted is not None and accepted_count >= args.stop_after_accepted:
            break
    if not units:
        atomic_csv(output_dir/"spec_scores.csv",rows,fields)
    db.close()
    cached_count=sum(r["processing_status"]=="cached" for r in rows)
    new_count=sum(r["processing_status"]=="success" for r in rows)
    print(f"Finished {len(rows)}/{len(units)}: {new_count} newly successful, {cached_count} cached, "
          f"{len(rows)-new_count-cached_count} unsuccessful; elapsed {time.monotonic()-run_started:.1f}s. "
          "Scores listed in order: clarity, specificity, traceability, tests.", flush=True)


if __name__ == "__main__": main()
