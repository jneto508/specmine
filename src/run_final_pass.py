"""Prepare, grade and screen a resumable cohort of 1,000 English OpenSpec packages."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
import json
import os
import re
import subprocess
import sys

from common import ROOT, OUTPUTS
from final_pass_cohort import MAX_BUNDLE_CHARS, accepted_grade, prepare, prior_units, reusable_grades
from final_pass_followups import (
    ERRORS, PRIOR_FIX_CUTOFF, completed_review, inspect_repository, inspect_spec, release_code_paths, reviewed_inputs,
)
from followup_fix_detection import write_csv, write_json
from rq1_clone_review import clip, infer
from rq1_git_inventory import git_text, read_json
from rq1_github import GitHub, stamp, utc
from rq1_mapping import read_csv, source_file
from score_specs import CRITERIA, SCORE_RESULT_PREFIX, check_ollama


SCORE_FIELDS = tuple(f"{name}_score" for name in CRITERIA)
MODEL_DEFAULT = "gemma4:12b"
OPEN_STATES = {"repository_unavailable", "history_scan_blocked"}
GRADE_BEGINS = re.compile(r"(openspec-[0-9a-f]{20}): begins \(")


@contextmanager
def run_lock(path):
    # OS locks release on interruption and allow the next invocation to resume.
    with path.open("a+b") as handle:
        if os.name == "nt":
            import msvcrt
            if not handle.tell():
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def timestamp(value):
    result = datetime.fromisoformat(value)
    if result.tzinfo is None:
        raise ValueError("Use an ISO date and time with a timezone for --as-of")
    return stamp(result.astimezone(timezone.utc))


def reviews(path, keys, fields):
    result = {}
    for row in read_csv(path):
        key = tuple(row[k].strip() for k in keys)
        if not all(key) or key in result or any(not row.get(k, "").strip() for k in fields):
            raise ValueError(f"Missing or duplicate review fields in {path.name}: {key}")
        result[key] = row
    return result


def fix_identity(candidate):
    pr = candidate["verified_candidate_pr_number"]
    return f"pr:{pr}" if pr else f"commit:{candidate['candidate_sha']}"


class FinalPass:
    def __init__(self, args, frozen):
        self.args, self.output = args, args.output
        self.cutoff = utc(frozen["audit_cutoff_utc"])
        self.units = {u["spec_id"]: u for u in frozen["units"]}
        if (len(self.units) != frozen["count"] or
                any(not re.fullmatch(r"openspec-[0-9a-f]{20}", k) for k in self.units)):
            raise ValueError("The frozen cohort is invalid")
        self.snapshots = self.output / "scans"
        self.snapshots.mkdir(exist_ok=True)
        self.votes = self.output / "triage"
        self.votes.mkdir(exist_ok=True)
        self.scans = {sid: read_json(path) for sid in self.units
                      if (path := self.snapshots / f"{sid}.json").exists()}
        self.model_votes = {sid: read_json(path) for sid in self.units
                            if (path := self.votes / f"{sid}.json").exists()}
        self.reused, history = reusable_grades(self.units.values())
        write_csv(self.output / "prior_grades.csv", history)
        earlier_landing = read_csv(OUTPUTS / "followup_fixed_order_2026-12-11/landing_grade_review.csv")
        if earlier_landing:
            write_csv(self.output / "prior_landing_grades.csv", [
                {**r, "selected_for_final_pass": r["spec_id"] in self.units} for r in earlier_landing
            ])
        self.current = self.read_current_grades(include_saved=True)
        self.anchor_reviews = {k[0]: r for k, r in reviews(
            self.output / "implementation_reviews.csv", ("spec_id",), ("implementation_sha", "target_branch", "reason")
        ).items()}
        self.fix_reviews = reviews(self.output / "fix_reviews.csv",
                                   ("spec_id", "implementation_sha", "candidate_sha"), ("decision", "reason"))
        if any(r["decision"] not in {"confirmed", "unrelated", "ambiguous"} for r in self.fix_reviews.values()):
            raise ValueError("Fix decisions must be confirmed, unrelated or ambiguous")
        self.window_reviews = reviews(self.output / "window_reviews.csv",
                                      ("spec_id", "implementation_sha", "branch_head"), ("reason",))
        previous = prior_units()
        self.prior = {sid: r for sid, r in reviewed_inputs(args.legacy_cache).items()
                      if sid in self.units and sid in previous and
                      self.units[sid]["document_hash"] == previous[sid]["document_hash"]}
        for sid, prior in self.prior.items():
            if sid not in self.scans and sid not in self.anchor_reviews and completed_review(prior, self.cutoff):
                scan = inspect_spec(self.units[sid], {}, self.cutoff, None, set(), prior, None)
                write_json(self.snapshots / f"{sid}.json", scan)
                self.scans[sid] = scan
        saved = self.output / "grading_settings.json"
        if saved.exists() and read_json(saved) != self.grade_settings():
            raise ValueError("This run has a different model or context setting. Use its original settings or a new output folder.")

    def grade_settings(self):
        return {"model": self.args.model, "ollama_url": self.args.ollama_url, "context": self.args.context}

    def read_current_grades(self, *, include_saved=False):
        paths = ("grades.csv", "grading/spec_scores.csv") if include_saved else ("grading/spec_scores.csv",)
        return {r["spec_id"]: r for path in paths
                for r in read_csv(self.output / path)
                if r["spec_id"] in self.units and r["document_hash"] == self.units[r["spec_id"]]["document_hash"]
                and r.get("grade_status") != "reused_strict_grade"}

    def grades(self):
        return self.current | self.reused

    def grades_complete(self):
        return sum(accepted_grade(row) for row in self.grades().values())

    def save_grades(self):
        grades = list(self.grades().values())
        write_csv(self.output / "grades.csv", grades, None if grades else [
            "spec_id", "repo_name", "document_hash", "processing_status", *SCORE_FIELDS,
        ])

    def results(self, sid):
        scan = self.scans.get(sid, {})
        have_fixes = set(scan.get("verified_fix_ids") or [])
        prior = self.prior.get(sid, {})
        # This lower-bound export was current on December 14. It cannot be reused
        # on an earlier cutoff without timestamps for the individual fixes.
        if (self.cutoff >= PRIOR_FIX_CUTOFF and sid not in self.anchor_reviews
                and scan.get("implementation_landed_sha", prior.get("implementation_sha")) == prior.get("implementation_sha")):
            have_fixes.update(x for x in prior.get("verified_fix_ids", "").split(" | ") if x)
        anchor = scan.get("implementation_landed_sha")
        manual_anchor = scan.get("implementation_status") == "reviewed"
        proposals = self.model_votes.get(sid, {})
        counts = Counter()
        for c in scan.get("candidate_rows", []):
            sha = c["candidate_sha"]
            identity = fix_identity(c)
            verdict = self.fix_reviews.get((sid, anchor, sha), {}).get("decision", "")
            vote = proposals.get(sha, {})
            proposal = vote.get("proposal") if vote.get("implementation_sha") == anchor else ""
            if identity in have_fixes:
                counts["confirmed"] += 1
            elif verdict == "confirmed" and manual_anchor:
                counts["confirmed"] += 1
                have_fixes.add(identity)
            elif verdict == "unrelated":
                counts["unrelated"] += 1
            else:
                counts["needs_review"] += 1
                if proposal == "confirmed":
                    counts["model_likely"] += 1
                if proposal:
                    counts["model_reviewed"] += 1
        count = scan.get("full_window_fix_count")
        window_status = scan.get("followup_status", "pending")
        if (count is None and manual_anchor and scan.get("window_elapsed_at_cutoff")
                and scan.get("pr_inventory_complete") and not scan.get("unmatched_pr_numbers")
                and not counts["needs_review"]
                and (sid, anchor, scan.get("pinned_branch_head")) in self.window_reviews):
            count = len(have_fixes)
            window_status = "reviewed_completed_window"
        outcome = ("verified_fix_found" if have_fixes else "completed_zero_fixes" if count == 0
                   else "likely_fix_needs_review" if counts["model_likely"] else "outcome_unresolved")
        return scan, counts, sorted(have_fixes), count, window_status, outcome

    def status(self, active=None, phase=True):
        grades = self.grades()
        rows = []
        for sid, unit in self.units.items():
            grade = grades.get(sid, {})
            grade_status = grade.get("grade_status") or (
                "graded" if accepted_grade(grade) else "grading" if sid == active else
                "grade_error" if grade else "pending"
            )
            scan, counts, fixes, count, window_status, outcome = self.results(sid)
            rows.append({
                **{k: unit[k] for k in ("spec_id", "repo_name", "change_dir", "selection_source", "document_hash")},
                "english_confidence_by_document": unit["english_confidence_by_document"],
                "grade_status": grade_status, "grade_error": grade.get("error"),
                "grade_source": grade.get("prompt_version"), "model": grade.get("model"),
                "mean_grade": grade.get("average_score"), "evidence_review_flag": grade.get("requires_evidence_review"),
                **{k: grade.get(k) for k in SCORE_FIELDS},
                "followup_status": window_status, "followup_outcome": outcome,
                "implementation_status": scan.get("implementation_status", "pending"),
                "implementation_sha": scan.get("implementation_landed_sha"),
                "target_branch": scan.get("target_branch"), "observed_branch_head": scan.get("pinned_branch_head"),
                "observation_start": scan.get("observation_start"), "observation_end": scan.get("observation_end"),
                "observed_through": scan.get("observed_through"),
                "window_elapsed": scan.get("window_elapsed_at_cutoff"),
                "implementation_candidates": len(scan.get("implementation_candidates", [])),
                "candidate_count": len(scan.get("candidate_rows", [])),
                "candidates_needing_review": counts["needs_review"], "model_reviewed_candidates": counts["model_reviewed"],
                "model_likely_fixes": counts["model_likely"],
                "verified_fixes_found": len(fixes), "verified_fix_ids": fixes, "full_180_day_fix_count": count,
                "github_pr_inventory_complete": scan.get("pr_inventory_complete"),
                "github_unmatched_prs": scan.get("unmatched_pr_numbers"),
                "scan_error": scan.get("scan_error") or scan.get("pr_inventory_error"),
            })
        write_csv(self.output / "spec_status.csv", rows)
        if phase:
            write_json(self.output / "summary.json", {
                "cohort_count": len(rows), "cutoff_utc": stamp(self.cutoff),
                "grades_complete": self.grades_complete(),
                "grade_status_counts": dict(Counter(r["grade_status"] for r in rows)),
                "followup_status_counts": dict(Counter(r["followup_status"] for r in rows)),
                "followup_outcome_counts": dict(Counter(r["followup_outcome"] for r in rows)),
            })

    def grade(self):
        target = self.args.stop_after_grades or len(self.units)
        if self.grades_complete() >= target:
            return True
        waiting = [u for sid, u in self.units.items() if sid not in self.reused]
        if self.args.stop_after_grades is not None:
            # Replay already accepted grades first, so the cap preserves every saved result.
            waiting.sort(key=lambda u: not accepted_grade(self.current.get(u["spec_id"], {})))
        ok, error = check_ollama(self.args.ollama_url, self.args.model, timeout=10)
        if not ok:
            print(error, file=sys.stderr)
            return False
        write_json(self.output / "grading_settings.json", self.grade_settings())
        bundles = self.output / "grading_queue.jsonl"
        # Include cached successes in each round so the grader's CSV is complete after resume.
        bundles.write_text("".join(json.dumps(u, ensure_ascii=False) + "\n" for u in waiting), encoding="utf-8")
        cmd = [sys.executable, "-X", "utf8", "-B", str(ROOT / "src/score_specs.py"),
               "--input", str(bundles), "--output-dir", str(self.output / "grading"),
               "--model", self.args.model, "--url", self.args.ollama_url, "--no-thinking",
               "--human-calibration", "--strict-rubric", "--evidence-mode", "approximate",
               "--num-ctx", str(self.args.context), "--num-predict", "3000",
               "--max-input-chars", str(MAX_BUNDLE_CHARS), "--emit-result-events"]
        if self.args.stop_after_grades is not None:
            cmd += ["--stop-after-accepted", str(target - len(self.reused))]
        for attempt in range(self.args.grade_rounds):
            print(f"Grading round {attempt + 1}/{self.args.grade_rounds}", flush=True)
            process = subprocess.Popen([*cmd, "--seed", str(42 + 2 * attempt)],
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                       encoding="utf-8", errors="replace", cwd=ROOT)
            try:
                for line in process.stdout:
                    if line.startswith(SCORE_RESULT_PREFIX):
                        row = json.loads(line.removeprefix(SCORE_RESULT_PREFIX))
                        self.current[row["spec_id"]] = row
                        self.status(phase=False)
                        continue
                    print(line.rstrip(), flush=True)
                    match = GRADE_BEGINS.search(line)
                    if match:
                        self.status(active=match[1], phase=False)
            finally:
                if process.poll() is None and sys.exc_info()[0] is not None:
                    process.terminate()
                process.wait()
                process.stdout.close()
                self.current.update(self.read_current_grades())
                self.status()
                self.save_grades()
            if self.grades_complete() >= target:
                return True
            if process.returncode:
                break
        return False

    def scan(self, selected=None, *, github=None, path_map=None):
        pending = defaultdict(list)
        for sid, u in self.units.items():
            if selected is not None and sid not in selected:
                continue
            scan = self.scans.get(sid)
            if (not scan or scan["followup_status"] in OPEN_STATES or scan.get("pr_inventory_error")
                    or self.anchor_reviews.get(sid) != scan.get("anchor_review")):
                pending[u["repo_name"]].append(u)
        if not pending:
            return
        if path_map is None:
            path_map = release_code_paths([u for specs in pending.values() for u in specs])
        cache = self.args.git_cache
        (cache / "scratch").mkdir(parents=True, exist_ok=True)
        if github is None:
            github = GitHub(self.output / "github_api_cache", self.args.api_budget)
            if not github.token:
                print("GitHub API is unauthenticated. If it reaches its rate limit, rerun with GH_TOKEN set.", flush=True)

        def work(specs):
            results = {}
            for sid, scan in inspect_repository(cache, github, specs, self.cutoff, path_map, self.prior,
                                                self.anchor_reviews, self.args.pr_pages):
                scan["anchor_review"] = self.anchor_reviews.get(sid)
                write_json(self.snapshots / f"{sid}.json", scan)
                results[sid] = scan
            return results

        total = sum(map(len, pending.values()))
        done = 0
        with ThreadPoolExecutor(max_workers=self.args.workers) as pool:
            futures = [pool.submit(work, specs) for specs in pending.values()]
            for future in as_completed(futures):
                result = future.result()
                self.scans.update(result)
                done += len(result)
                for sid, row in result.items():
                    print(f"GitHub {done}/{total} {self.units[sid]['repo_name']} {row['followup_status']}", flush=True)
                self.status()

    def triage(self):
        if self.args.triage_per_spec == 0:
            return
        todo = []
        for sid, scan in self.scans.items():
            anchor = scan.get("implementation_landed_sha")
            votes = self.model_votes.get(sid, {})
            _, _, fixes, _, _, _ = self.results(sid)
            candidates = [c for c in scan.get("candidate_rows", []) if c["priority"].startswith(("1", "2", "3"))
                          and (sid, anchor, c["candidate_sha"]) not in self.fix_reviews
                          and fix_identity(c) not in fixes]
            top = sorted(candidates, key=lambda c: (c["priority"], not c["changed_test_paths"],
                                                   c["candidate_landed_at"], c["candidate_sha"]))[:self.args.triage_per_spec]
            todo.extend((sid, scan, c) for c in top if not (
                (vote := votes.get(c["candidate_sha"], {})).get("implementation_sha") == anchor
                and vote.get("model") == self.args.model and vote.get("proposal")
            ))
        if not todo:
            return
        ok, error = check_ollama(self.args.ollama_url, self.args.model, timeout=10)
        if not ok:
            print(f"Triage pending. {error}", file=sys.stderr)
            return
        for index, (sid, scan, c) in enumerate(todo, 1):
            sha, anchor = c["candidate_sha"], c["implementation_sha"]
            vote = {"implementation_sha": anchor, "model": self.args.model}
            paths = list(dict.fromkeys(c["focal_path_overlap"] + c["other_implementation_path_overlap"] +
                                      c["changed_test_paths"] + c["all_changed_paths"]))
            paths = [p for p in paths if source_file(p)][:4]
            clone = Path(scan["clone_path"])
            diff_options = ["--literal-pathspecs", "diff", "--no-ext-diff", "--no-textconv", "--no-color", "-U2"]
            try:
                pair = {"implementation_sha": anchor, "candidate_sha": sha, "candidate_message": c["subject"],
                        "implementation_message": git_text(clone, "show", "-s", "--format=%s", anchor)}
                for name, before, after in (("implementation", f"{anchor}^1", anchor),
                                            ("candidate", c["candidate_parent_sha"], sha)):
                    pair[name + "_patch"] = "\n".join(clip(git_text(
                        clone, *diff_options, before, after, "--", path, timeout=30
                    ), 1600) for path in paths)
                vote.update(infer({"evidence": pair}, self.args.model, url=self.args.ollama_url))
            except ERRORS as error:
                vote["error"] = str(error)[-600:]
            votes = self.model_votes.setdefault(sid, {})
            votes[sha] = vote
            write_json(self.votes / f"{sid}.json", votes)
            print(f"Fix triage {index}/{len(todo)} {sid} {sha[:9]} {vote.get('proposal', 'error')}", flush=True)
            self.status()

    def export(self, *, include_grade_export=True):
        self.status()
        if include_grade_export:
            self.save_grades()
        candidates, anchors = [], []
        for sid, scan in self.scans.items():
            anchors.extend(scan.get("implementation_candidates", []))
            for row in scan.get("candidate_rows", []):
                vote = self.model_votes.get(sid, {}).get(row["candidate_sha"], {})
                if vote.get("implementation_sha") != row["implementation_sha"]:
                    vote = {}
                manual = self.fix_reviews.get((sid, row["implementation_sha"], row["candidate_sha"]), {})
                candidates.append({**row, "model_proposal": vote.get("proposal"), "model_reason": vote.get("reason"),
                                   "model_error": vote.get("error"), "manual_decision": manual.get("decision"),
                                   "manual_reason": manual.get("reason")})
        write_csv(self.output / "followup_candidates.csv", candidates, None if candidates else [
            "spec_id", "repo_name", "implementation_sha", "candidate_sha", "candidate_landed_at", "subject",
            "priority", "evidence_urls", "model_proposal", "manual_decision",
        ])
        write_csv(self.output / "implementation_candidates.csv", anchors, None if anchors else [
            "spec_id", "repo_name", "branch", "integration_sha", "landed_at", "anchor_signal",
            "subject", "matched_task_paths",
        ])


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("phase", nargs="?", choices=("all", "prepare", "grade", "scan", "triage", "report"), default="all")
    parser.add_argument("--output", type=Path, default=OUTPUTS / "final_pass_1000")
    parser.add_argument("--count", type=int, help="Defaults to 1000 on a fresh run. Use a separate folder for a smoke test.")
    parser.add_argument("--as-of", type=timestamp, help="Freeze the observation cutoff on a fresh run.")
    parser.add_argument("--git-cache", type=Path, help="Dedicated public bare clones. Defaults to git_cache under --output.")
    parser.add_argument("--legacy-cache", type=Path, default=Path("D:/SpecMine-RQ1"))
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--model", default=MODEL_DEFAULT)
    parser.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    parser.add_argument("--context", type=int, default=32768)
    parser.add_argument("--grade-rounds", type=int, default=3)
    parser.add_argument("--stop-after-grades", type=int,
                        help="Save and pause at a total number of accepted grades, including reused grades.")
    parser.add_argument("--triage-per-spec", type=int, default=3, help="Top candidate patches per spec. Set 0 for Git-only screening.")
    parser.add_argument("--api-budget", type=int, default=2500, help="REST calls allowed per invocation.")
    parser.add_argument("--pr-pages", type=int, default=16, help="REST pages per base branch. Capped results are marked partial.")
    args = parser.parse_args()
    if min(args.context, args.workers, args.grade_rounds, args.api_budget, args.pr_pages) < 1 or (
            args.count is not None and args.count < 1) or args.triage_per_spec < 0:
        parser.error("Counts and limits must be positive except --triage-per-spec, which can be zero")
    if args.stop_after_grades is not None and (args.stop_after_grades < 1 or args.phase not in {"grade", "all"}):
        parser.error("--stop-after-grades requires a positive count and the grade or all phase")
    endpoint = urlsplit(args.ollama_url)
    if endpoint.scheme != "http" or endpoint.hostname not in {"127.0.0.1", "::1", "localhost"} or (
            endpoint.username or endpoint.password or endpoint.path.rstrip("/") or endpoint.query or endpoint.fragment):
        parser.error("Use a local Ollama HTTP URL")
    args.output = args.output.resolve()
    args.git_cache = (args.git_cache or args.output / "git_cache").resolve()
    args.output.mkdir(parents=True, exist_ok=True)
    try:
        with run_lock(args.output / ".run.lock"):
            path = args.output / "cohort.json"
            if path.exists():
                frozen = read_json(path)
                if ((args.count is not None and args.count != frozen["count"]) or
                        (args.as_of and args.as_of != frozen["audit_cutoff_utc"])):
                    raise ValueError("Cohort size and cutoff are frozen. Use a new output folder for a new cohort.")
            else:
                frozen = prepare(args.output, args.count or 1000, args.as_of or
                                 timestamp(datetime.now(timezone.utc).isoformat()))
            if args.stop_after_grades is not None and args.stop_after_grades > frozen["count"]:
                raise ValueError("--stop-after-grades cannot exceed the frozen cohort size")
            job = FinalPass(args, frozen)
            job.status()
            complete = True
            if args.phase in ("grade", "all"):
                complete = job.grade()
            if args.stop_after_grades is not None and args.stop_after_grades < frozen["count"]:
                job.export()
                total = job.grades_complete()
                if complete:
                    print(f"Saved checkpoint at {total} accepted grades. Resume with the same output folder.", flush=True)
                    return 0
                print(f"Saved {total} accepted grades. The target was not reached. Rerun to continue.", file=sys.stderr)
                return 2
            if args.phase in ("scan", "all"):
                job.scan()
            if args.phase in ("triage", "all"):
                job.triage()
            job.export()
            print(f"Results: {args.output / 'spec_status.csv'}", flush=True)
            if not complete:
                print("Some specs still need a validated grade. Inspect spec_status.csv and rerun to resume.", file=sys.stderr)
                return 2
            return 0
    except (OSError, RuntimeError, ValueError, KeyError) as error:
        print(f"SpecMine final pass: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Interrupted. Run the same command to resume from saved checkpoints.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
