"""Screen GitHub history as the final-pass grader accepts each specification."""

from argparse import ArgumentParser
from collections import Counter
from contextlib import closing
from pathlib import Path
import json
import sqlite3
import sys
import time

from common import OUTPUTS
from final_pass_followups import release_code_paths
from followup_fix_detection import write_json
from rq1_git_inventory import read_json
from rq1_github import GitHub
from run_final_pass import FinalPass, MODEL_DEFAULT, OPEN_STATES, run_lock
from score_specs import CRITERIA


PROMPT_VERSION = "rubric_strict_v2_approximate_v1_human_v1"


def cached_grades(source, units, model):
    """Read committed successes without opening the grading process's live CSV."""
    db = source / "grading/score_cache.sqlite3"
    if not db.is_file():
        return {}
    results = {}
    with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as connection:
        rows = connection.execute("""
            SELECT spec_id, document_hash, result_json FROM grades
            WHERE status = 'success' AND model = ? AND prompt_version = ?
            ORDER BY rowid
        """, (model, PROMPT_VERSION)).fetchall()
    for sid, digest, payload in rows:
        if sid not in units or digest != units[sid]["document_hash"]:
            continue
        result = json.loads(payload)
        scores = {f"{key}_score": result[key]["score"] for key in CRITERIA}
        if any(type(value) is not int or not 1 <= value <= 5 for value in scores.values()):
            continue
        results[sid] = {"spec_id": sid, "document_hash": digest, **scores,
                        "processing_status": "success", "model": model, "prompt_version": PROMPT_VERSION,
                        "average_score": sum(scores.values()) / len(scores)}
    return results


def watch(source, job, limit, interval, wave_size):
    settings_path = source / "grading_settings.json"
    github = GitHub(job.output / "github_api_cache", job.args.api_budget)
    if not github.token:
        print("GitHub PR access is unauthenticated. Unavailable PR metadata is recorded as incomplete.", flush=True)
    path_map = release_code_paths(list(job.units.values()))
    attempted = {sid for sid, scan in job.scans.items()
                 if scan["followup_status"] not in OPEN_STATES and not scan.get("pr_inventory_error")}
    last_progress = None
    while True:
        try:
            model = read_json(settings_path)["model"] if settings_path.is_file() else MODEL_DEFAULT
            job.current = cached_grades(source, job.units, model)
        except sqlite3.OperationalError as error:
            if "locked" not in str(error).lower() and "no such table" not in str(error).lower():
                raise
            time.sleep(interval)
            continue
        eligible = list(dict.fromkeys([*job.reused, *job.current]))[:limit]
        scanned = sum(sid in attempted for sid in eligible)
        progress = {
            "target": limit, "accepted_grades_seen": len(eligible),
            "history_screens_attempted": scanned,
            "followup_status_counts": dict(Counter(job.scans[sid]["followup_status"]
                                                  for sid in eligible if sid in attempted)),
        }
        if progress != last_progress:
            write_json(job.output / "scan_progress.json", progress)
            job.export(include_grade_export=False)
            print(f"Follow-ups {scanned}/{len(eligible)} accepted grades seen ({limit} target)", flush=True)
            last_progress = progress
        pending = [sid for sid in eligible if sid not in attempted][:wave_size]
        if pending:
            job.scan(set(pending), github=github, path_map=path_map)
            attempted.update(sid for sid in pending if sid in job.scans)
        elif len(eligible) == limit:
            print(f"Finished the GitHub screening queue at {limit} grades. See {job.output / 'scan_progress.json'}",
                  flush=True)
            return
        else:
            time.sleep(interval)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--grade-run", type=Path, default=OUTPUTS / "final_pass_1000")
    parser.add_argument("--until-grades", type=int, default=500)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--api-budget", type=int, default=2500)
    parser.add_argument("--pr-pages", type=int, default=16)
    parser.add_argument("--git-cache", type=Path)
    parser.add_argument("--legacy-cache", type=Path, default=Path("D:/SpecMine-RQ1"))
    args = parser.parse_args()
    if min(args.until_grades, args.workers, args.api_budget, args.pr_pages) < 1:
        parser.error("Counts and limits must be positive")
    source = args.grade_run.resolve()
    args.output = source / "parallel_followups"
    args.git_cache = (args.git_cache or args.output / "git_cache").resolve()
    args.model, args.ollama_url, args.context = MODEL_DEFAULT, "http://127.0.0.1:11434", 32768
    try:
        frozen = read_json(source / "cohort.json")
        if args.until_grades > frozen["count"]:
            raise ValueError("The target exceeds the saved cohort size")
        args.output.mkdir(parents=True, exist_ok=True)
        with run_lock(args.output / ".run.lock"):
            watch(source, FinalPass(args, frozen), args.until_grades, interval=20, wave_size=20)
        return 0
    except (OSError, RuntimeError, ValueError, KeyError, sqlite3.Error) as error:
        print(f"SpecMine parallel follow-ups: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Stopped parallel follow-ups. Finished snapshots are saved.", flush=True)
        return 130


if __name__ == "__main__":
    sys.exit(main())
