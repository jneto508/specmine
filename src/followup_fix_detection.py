"""Run the scored-cohort RQ1 analysis without changing grading output."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import csv
import hashlib
import json
from pathlib import Path

from common import publish_csv
from rq1_github import GitHub, stamp, utc
from rq1_mapping import local_evidence, mapping_for, read_csv


ROOT = Path(__file__).resolve().parent.parent
SCORES = ROOT / "outputs" / "spec_scores_human_calibrated_50_2026-11-11.csv"
SCORE_COLUMNS = ("clarity_score", "specificity_score", "traceability_score", "tests_score", "average_score")


def write_json(path, data):
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def write_csv(path, rows, fields=None):
    fields = fields or list(dict.fromkeys(key for row in rows for key in row))
    temp = path.with_suffix(path.suffix + ".tmp")
    with temp.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({
                key: json.dumps(value, ensure_ascii=False, separators=(",", ":"))
                if isinstance(value, (list, dict)) else value
                for key, value in row.items()
            })
    publish_csv(temp, path)


def load_cohort(path):
    cohort = read_csv(path)
    if not cohort or len({row["spec_id"] for row in cohort}) != len(cohort):
        raise ValueError("Scoring input needs unique, nonempty spec IDs")
    for row in cohort:
        for field in ("source_paths", "artifact_content_shas"):
            row[field] = json.loads(row[field])
        if not row["source_paths"] or not row["repo_name"] or not row["change_dir"]:
            raise ValueError(f"Incomplete scoring provenance for {row['spec_id']}")
    return cohort


def load_reviews(output):
    manual = defaultdict(list)
    for row in read_csv(output / "implementation_adjudications.csv"):
        manual[row["spec_id"]].append(row)
    prior = {}
    with (ROOT / "research/rq1_followup_pilot.jsonl").open(encoding="utf-8") as stream:
        for line in stream:
            item = json.loads(line)
            if item["implementation_status"] == "confirmed":
                prior[item["spec_id"]] = item
    return prior, manual


def map_all(github, cohort, out, args):
    local, profile = local_evidence(ROOT, cohort)
    write_csv(out / "spec_links_profile.csv", profile)
    prior, manual = load_reviews(out)
    results = {}
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {
            pool.submit(mapping_for, github, s, local, prior, manual[s["spec_id"]], args.artifact_pages): s
            for s in cohort
        }
        for future in as_completed(futures):
            s = futures[future]
            results[s["spec_id"]] = future.result()
            mapped = results[s["spec_id"]]
            print(
                f"Mapping {len(results)}/{len(cohort)} {s['repo_name']}: "
                f"{mapped['status']}, {len(mapped['implementation_candidates'])} hypotheses", flush=True,
            )
    ordered = [results[s["spec_id"]] for s in cohort]
    write_json(out / "mapping_checkpoint.json", ordered)
    write_csv(out / "focal_change_mapping.csv", [
        {key: value for key, value in row.items() if key != "code_refs"}
        | {"code_refs": row["code_refs"], "mapping_status": row["status"]}
        for row in ordered
    ])
    audit = Counter(row["status"] for row in ordered)
    print(f"Implementation mapping audit: {dict(audit)}", flush=True)
    return ordered


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("--scores", type=Path, default=SCORES)
    p.add_argument("--output", type=Path, default=ROOT / "outputs/followup_fix_detection_2026-11-16")
    p.add_argument("--phase", choices=("map", "history", "evidence", "build", "all"), default="all")
    p.add_argument("--as-of", default="2026-11-16T05:00:00Z", help="Frozen inclusive data cutoff in UTC")
    p.add_argument("--workers", type=int, default=5)
    p.add_argument("--artifact-pages", type=int, default=2)
    p.add_argument("--api-budget", type=int)
    p.add_argument("--history-pages", type=int, default=30)
    p.add_argument("--file-budget", type=int, default=150, help="Max evidence items per validated repository per run")
    p.add_argument("--offline", action="store_true")
    args = p.parse_args()
    if min(args.workers, args.artifact_pages, args.history_pages, args.file_budget) < 1:
        p.error("Workers, page limits and per-repository evidence budget must be positive")
    output = args.output.resolve()
    if output == (ROOT / "outputs").resolve() or output == ROOT:
        p.error("Use a dedicated run directory")
    output.mkdir(parents=True, exist_ok=True)
    scores = args.scores.resolve()
    score_hash = hashlib.sha256(scores.read_bytes()).hexdigest()
    manifest_path = output / "run_manifest.json"
    previous = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}
    cutoff = stamp(utc(args.as_of))
    if previous and (previous["score_sha256"] != score_hash or previous["as_of"] != cutoff):
        p.error("Choose a new output directory for a different scoring file or cutoff")
    cohort = load_cohort(scores)
    github = GitHub(output / "api_cache", args.api_budget or 60, args.offline)
    if args.api_budget is None and github.token:
        github.budget = 4500
    manifest = {
        "score_input": str(scores), "score_sha256": score_hash, "as_of": cutoff, "specifications": len(cohort),
        "repositories": len({s["repo_name"] for s in cohort}), "window_days": 180,
        "parameters": {k: str(v) if isinstance(v, Path) else v for k, v in vars(args).items()},
        "sources": ["SpecMine Parquet", "GitHub REST API", "GitHub public history and diff pages"],
        "last_started_at": stamp(datetime.now(timezone.utc)),
        "authentication": github.auth_mode, "network_runs": previous.get("network_runs", []),
        "api_requests": 0, "public_web_requests": 0, "api_remaining": None, "api_block": None,
    }
    write_json(manifest_path, manifest)
    mappings = None
    try:
        if args.phase in ("map", "all"):
            mappings = map_all(github, cohort, output, args)
        if args.phase in ("history", "evidence", "build", "all"):
            if mappings is None:
                mappings = json.loads((output / "mapping_checkpoint.json").read_text(encoding="utf-8"))
            if args.phase in ("history", "all"):
                from rq1_history import collect_all
                collect_all(github, mappings, output, args)
            if args.phase in ("evidence", "all"):
                from rq1_history import collect_targeted
                collect_targeted(github, mappings, output)
            from rq1_outputs import build_outputs
            build_outputs(cohort, mappings, output, cutoff, ROOT)
    finally:
        write_json(output / f"api_errors_{args.phase}.json", github.errors)
        stats = {
            "phase": args.phase, "authentication": github.auth_mode, "rest_requests": github.api_count,
            "public_web_requests": github.web_count, "cache_hits": github.cache_hits,
            "rest_remaining": github.remaining, "rest_block": github.api_block, "retrieval_errors": len(github.errors),
        }
        manifest["network_runs"].append(stats)
        manifest.update(api_requests=github.api_count, public_web_requests=github.web_count,
                        api_remaining=github.remaining, api_block=github.api_block)
        if mappings:
            manifest["mapping_statuses"] = dict(Counter(m["status"] for m in mappings))
        manifest["metrics"] = (json.loads((output / "run_metrics.json").read_text(encoding="utf-8"))
                               if (output / "run_metrics.json").exists() else None)
        write_json(manifest_path, manifest)


if __name__ == "__main__":
    main()
