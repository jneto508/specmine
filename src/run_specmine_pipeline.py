"""Grade OpenSpec bundles and review follow-up Git changes with local Ollama.

Run a batch of prepared candidates with "triage". Use "full" to run both
model passes from the stored specification bundles and the Git cache.
"""

from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
from pathlib import Path
import json
import re
import subprocess
import sys

from common import read_units
from followup_fix_detection import ROOT, SCORES, SCORE_COLUMNS, write_csv, write_json
from rq1_git_inventory import (
    COHORT_RUN, cache_all, cache_repository, pack_evidence, read_json,
    review_journal, scan_all, setup, triage_evidence, triage_queue,
)
from rq1_github import stamp, utc
from rq1_mapping import read_csv
from score_specs import check_ollama


OLLAMA = "http://127.0.0.1:11434"
DEFAULT_MODEL = "gemma4:12b"
DEFAULT_CACHE = Path("D:/SpecMine-RQ1")
COHORT_CUTOFF = "2026-11-16T16:56:16.370512Z"


def load_specifications(limit):
    """Load the exact proposal, design, and tasks bundles used by the cohort."""
    units = {row["spec_id"]: row for row in read_units(ROOT / "outputs/spec_units.jsonl")}
    previous = read_csv(SCORES)
    mappings = {row["spec_id"]: row for row in read_json(COHORT_RUN / "mapping_checkpoint.json")}
    if not previous:
        raise ValueError("The calibrated cohort CSV is missing or empty")
    if limit is not None and limit > len(previous):
        raise ValueError(f"The current cohort contains {len(previous)} specifications")
    selected = []
    for row in previous[:limit]:
        unit = units[row["spec_id"]]
        mapping = mappings[row["spec_id"]]
        digest = sha256(unit["text"].encode("utf-8")).hexdigest()
        if digest != unit["document_hash"] or digest != row["document_hash"] or any(
            unit[key] != mapping[key] for key in ("repo_name", "change_dir", "source_paths", "artifact_content_shas")
        ):
            raise ValueError(f"The stored spec differs from its reviewed version: {row['spec_id']}")
        selected.append((unit, mapping))
    return selected


def grade_specifications(specifications, model, output):
    print(f"1. Loading {len(specifications)} specification bundles and scoring them with {model}", flush=True)
    bundles = output / "spec_units.jsonl"
    bundles.write_text("".join(json.dumps(unit, ensure_ascii=False) + "\n" for unit, _ in specifications), encoding="utf-8")
    grades = output / "grades"
    subprocess.run([
        sys.executable, "-X", "utf8", "-B", str(ROOT / "src/score_specs.py"),
        "--input", str(bundles), "--output-dir", str(grades), "--model", model,
        "--url", OLLAMA, "--no-thinking", "--evidence-mode", "approximate", "--human-calibration",
    ], cwd=ROOT, check=True)
    scores_path = grades / "spec_scores.csv"
    scores = {row["spec_id"]: row for row in read_csv(scores_path)}
    incomplete = [
        unit["spec_id"] for unit, _ in specifications
        if not all(scores.get(unit["spec_id"], {}).get(key) in {"1", "2", "3", "4", "5"} for key in SCORE_COLUMNS[:4])
    ]
    if incomplete:
        raise RuntimeError(
            f"{len(incomplete)} specs are missing rubric scores. Inspect {scores_path} and rerun to resume."
        )
    return scores_path


def scan_git_history(cache, output, mappings, scores_path, cutoff, workers):
    print("2. Finding landed changes and screening the next 180 days of Git history", flush=True)
    manifest = cache / "repository_manifest.json"
    if manifest.exists():
        repos = read_json(manifest)
        missing = {m["repo_name"] for m in mappings} - repos.keys()
        for name in sorted(missing):
            repos[name] = cache_repository(cache, name)
        if missing:
            write_json(manifest, repos)
    else:
        repos = cache_all(cache, mappings, workers)
    write_json(output / "repository_manifest.json", repos)
    # Use reviewed mappings and decisions as evidence while writing demo results separately.
    for name in ("reviewed_implementation_links.json", "independent_adjudications.json"):
        path = cache / name
        if path.exists():
            write_json(output / name, read_json(path))
    scan_all(output, mappings, workers, cutoff, scores_path=scores_path)
    print("3. Saving paired implementation and candidate diffs", flush=True)
    pack_evidence(output, workers, per_spec=4)


def batch_plan(source, output, model, limit):
    """Freeze a set of candidates so restarting cannot advance to another batch."""
    path = output / "candidate_batch.json"
    if path.exists():
        return read_json(path)
    queue = triage_queue(source, model, review_journal(source))
    plan = [
        {
            "spec_id": item["spec_id"], "candidate_sha": item["sha"],
            "repo_name": candidate["repo_name"], "implementation_sha": candidate["implementation_sha"],
            "subject": candidate["subject"], "evidence_card": item["path"],
        }
        for candidate, item in queue[:limit]
    ]
    write_json(path, plan)
    return plan


def review_followups(source, output, model, limit):
    plan = batch_plan(source, output, model, limit)
    keys = [(row["spec_id"], row["candidate_sha"]) for row in plan]
    print(f"Reviewing the saved batch of {len(keys)} candidates with local Ollama ({model})", flush=True)
    if keys:
        triage_evidence(source, len(keys), model, batch_keys=keys)
    journal = review_journal(source)
    fields = ("label", "proposal", "reason", "origin_quote", "change_quote", "quote_check_passed", "seconds", "error")
    results = []
    for row in plan:
        result = journal.get((row["spec_id"], row["candidate_sha"], model), {})
        results.append({**row, "model": model, **{key: result.get(key) for key in fields}})
    csv_path = output / "followup_model_review.csv"
    write_csv(csv_path, results, [
        "spec_id", "candidate_sha", "repo_name", "implementation_sha", "subject", "evidence_card", "model", *fields,
    ])
    summary = Counter(row["proposal"] or "pending_or_error" for row in results)
    write_json(output / "batch_summary.json", {"scheduled": len(plan), "model": model, "proposals": dict(summary)})
    print(f"Model proposals: {dict(summary)}. Results: {csv_path}", flush=True)
    return 1 if summary["pending_or_error"] else 0


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("triage", "full"), help="Review the prepared queue or run grading and Git review")
    parser.add_argument("--root", type=Path, default=DEFAULT_CACHE, help="Git and evidence cache on D:")
    parser.add_argument("--run-name", help="Name of the saved run under the cache's batches directory")
    parser.add_argument("--spec-limit", type=int, help="Grade the first N specs of the existing cohort in full mode")
    parser.add_argument("--review-limit", type=int, default=25, help="Maximum number of candidates in the saved batch")
    parser.add_argument("--workers", type=int, default=4, help="Parallel Git tasks")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--dry-run", action="store_true", help="Preview the work without starting the model")
    args = parser.parse_args()
    if min(args.review_limit, args.workers) < 1 or (args.spec_limit is not None and args.spec_limit < 1):
        parser.error("Batch, worker and specification limits must be positive")
    if args.mode == "triage" and args.spec_limit is not None:
        parser.error("--spec-limit applies to full mode")
    run_name = args.run_name or ("presentation-triage-01" if args.mode == "triage" else "presentation-full")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", run_name):
        parser.error("--run-name must use letters, digits, hyphens, or underscores")
    cache = args.root.resolve()
    output = cache / "batches" / run_name
    settings_path = output / "run_settings.json"
    prior = read_json(settings_path) if settings_path.exists() else {}
    settings = {"mode": args.mode, "model": args.model, "review_limit": args.review_limit, "spec_limit": args.spec_limit}
    if prior and any(prior.get(key) != value for key, value in settings.items()):
        parser.error("These settings differ from the saved run. Use a new --run-name.")

    try:
        if args.mode == "full":
            specifications = load_specifications(args.spec_limit)
            # Replay the currently reviewed cohort at its existing observation cutoff.
            summary_path = cache / "scan_summary.json"
            summary = read_json(summary_path) if summary_path.exists() else {}
            cutoff = utc(prior.get("observation_cutoff") or summary.get("observation_cutoff") or COHORT_CUTOFF)
            settings["observation_cutoff"] = stamp(cutoff)
            source = output
        else:
            source = cache

        plan_path = output / "candidate_batch.json"
        if args.dry_run:
            if plan_path.exists():
                print(f"Saved batch of {len(read_json(plan_path))} candidates")
            elif args.mode == "full":
                print(f"Load and grade {len(specifications)} specs, scan to {stamp(cutoff)}, review up to {args.review_limit} candidates")
            else:
                queue = triage_queue(source, args.model, review_journal(source))
                print(f"{len(queue)} pending candidates. Next batch: {min(args.review_limit, len(queue))}")
                for candidate, item in queue[:args.review_limit]:
                    print(f"  {candidate['repo_name']} {item['sha'][:10]} {candidate['subject']}")
            print(f"Output directory: {output}")
            return 0

        ok, error = check_ollama(OLLAMA, args.model, timeout=10)
        if not ok:
            raise RuntimeError(error)
        setup(cache)
        setup(output)
        write_json(settings_path, settings)
        if args.mode == "full" and not plan_path.exists():
            scores_path = grade_specifications(specifications, args.model, output)
            scan_git_history(cache, output, [mapping for _, mapping in specifications], scores_path, cutoff, args.workers)
        return review_followups(source, output, args.model, args.review_limit)
    except (KeyError, OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as error:
        print(f"SpecMine: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
