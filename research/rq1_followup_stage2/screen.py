"""Screen frozen metadata and build the stage-two CSVs."""

import argparse
from collections import defaultdict
import csv
from datetime import datetime, timezone
import gzip
import json
from pathlib import Path
import re
import subprocess

import duckdb

from collect import HERE, SEEDS


RESULT_FIELDS = (
    "spec_id", "tool", "repo_name", "implementation_pr_number",
    "implementation_pr_id", "implementation_merge_sha", "observation_start",
    "observation_end", "window_complete", "candidate_fix_prs", "confirmed_fix_prs",
    "confirmed_fix_count", "possible_fix_count", "coverage_status", "adjudication_notes",
)
LEDGER_FIELDS = (
    "spec_id", "tool", "repo_name", "implementation_pr_number", "candidate_kind",
    "candidate_pr_number", "candidate_github_pr_id", "candidate_release_pr_row_ids",
    "integration_sha", "first_parent_sha", "integration_at", "timestamp_source",
    "overlapping_paths", "reference_evidence", "classification", "evidence",
    "candidate_url", "patch_url", "supporting_url",
)
SCOPED_REVIEWS = {
    "Azure/go-workflow": (7, "Reviewed four overlapping PRs. The other integrations concern CI, context/logging, and an OTel contribution."),
    "Litash/moomoo-api-mcp": (5, "Five landed commits concern packaging, README edits or connection host/port configuration. No tracked-path or timeline candidates surfaced."),
}


def iso(value):
    return datetime.fromisoformat(value).astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def release_metadata():
    with duckdb.connect() as db:
        db.execute((HERE.parent / "rq1_followup_pilot.sql").read_text(encoding="utf-8"))
        packages = {
            (tool, repo, package, number): (paths, tasks, release_id)
            for tool, repo, package, number, paths, tasks, release_id in db.execute(
                """SELECT tool, repo_name, change_dir, pr_number,
                          changed_code_paths, matched_task_paths, release_pr_row_id
                   FROM rq1_candidates"""
            ).fetchall()
        }
        release_ids = {
            (tool, repo, number): ids
            for tool, repo, number, ids in db.execute(
                """SELECT tool, repo_name, pr_number, list(DISTINCT id ORDER BY id)
                   FROM 'data/pull_requests.parquet' GROUP BY 1,2,3"""
            ).fetchall()
        }
    return packages, release_ids


def landing_for_reference(clone, sha, implementation, head, history):
    """Find the earliest first-parent descendant of an off-chain reference."""
    def contains(commit):
        return subprocess.run(
            ["git", "-C", str(clone), "merge-base", "--is-ancestor", sha, commit],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
        ).returncode == 0

    if not sha or not re.fullmatch(r"[0-9a-f]{40}", sha) or not contains(head) or contains(implementation):
        return None
    low, high = 0, len(history) - 1
    while low < high:
        middle = (low + high) // 2
        if contains(history[middle]["sha"]):
            high = middle
        else:
            low = middle + 1
    return history[low]["sha"]


def references(snapshot, clone):
    repo = snapshot["seed"]["repo_name"]
    impl = snapshot["implementation"]
    commits, pull_numbers = defaultdict(set), defaultdict(set)
    chain = {row["sha"] for row in snapshot["history"]}
    reference_landings = snapshot.setdefault("reference_landings", {})
    events = [(None, event) for event in snapshot["timeline"]]
    for issue, thread in snapshot.get("linked_issues", {}).items():
        events.extend((issue, event) for event in thread)
    for issue, event in events:
        if event.get("at") and iso(event["at"]) > snapshot["seed"]["collection_cutoff_at"]:
            continue
        source = event.get("source_url") or ""
        reference = event.get("commit_sha")
        reason = f'issue #{issue} {event["event"]}' if issue else f'implementation timeline {event["event"]}'
        if reference:
            if reference in chain:
                landed = reference
            else:
                if reference not in reference_landings:
                    if clone is None:
                        raise ValueError(f"Frozen snapshot lacks a landing lookup for {reference}")
                    reference_landings[reference] = landing_for_reference(
                        clone, reference, impl["merge_commit_sha"],
                        snapshot["seed"]["scanned_branch_head_sha"], snapshot["history"],
                    )
                landed = reference_landings[reference]
            if landed:
                commits[landed].add(f"{reason} commit {reference}")
            for pr in snapshot.get("reference_associations", {}).get(reference, []):
                pull_numbers[pr["number"]].add(f"{reason} commit {reference} associates with PR #{pr['number']}")
        match = re.fullmatch(rf"https://github\.com/{re.escape(repo)}/pull/(\d+)", source, re.I)
        if match:
            pull_numbers[int(match[1])].add(f"{reason} {source}")
    return commits, pull_numbers


def screen(snapshot, clone, paths, release_ids, judgments):
    seed = snapshot["seed"]
    repo = seed["repo_name"]
    tool = seed["implementation_candidates"][0]["release_tool"]
    implementation = snapshot["implementation"]
    start, end = seed["candidate_window_start_at"], seed["candidate_window_end_at"]
    window_end = min(end, seed["collection_cutoff_at"])
    chain = {row["sha"] for row in snapshot["history"]}
    prs_by_sha = defaultdict(dict)
    for pr in snapshot["pulls"]:
        sha = pr["merge_commit_sha"]
        if sha in chain and pr["base"] == implementation["base"]:
            prs_by_sha[sha][pr["number"]] = pr

    commit_refs, pr_refs = references(snapshot, clone)
    tracked = set(paths)
    records = []
    in_window = 0
    for commit in snapshot["history"]:
        sha = commit["sha"]
        pulls = list(prs_by_sha[sha].values())
        matched = sorted({path for _, old, new in commit["paths"] for path in (old, new) if path in tracked})
        for status, old, new in commit["paths"]:
            if status.startswith("R") and old in tracked:
                tracked.remove(old)
                tracked.add(new)

        integration_times = (
            [iso(pr["merged_at"]) for pr in pulls] if pulls else [iso(commit["at"])]
        )
        if any(start < timestamp <= window_end for timestamp in integration_times):
            in_window += 1
        for pr in pulls or [None]:
            number = pr["number"] if pr else None
            timestamp = iso(pr["merged_at"] if pr else commit["at"])
            related = sorted(commit_refs.get(sha, set()) | pr_refs.get(number, set()))
            if not (start < timestamp <= window_end and (matched or related)):
                continue
            override = judgments.get(str(number)) if pr else None
            if override is None:
                override = next((value for key, value in judgments.items() if len(key) == 12 and sha.startswith(key)), None)
            if override is None:
                override = (
                    "possible",
                    "Tracked-path or timeline evidence supports screening. Corrective behavior and causal attribution remain unverified.",
                )
            url = pr["html_url"] if pr else f"https://github.com/{repo}/commit/{sha}"
            records.append(dict(
                spec_id=seed["spec_id"], tool=tool, repo_name=repo,
                implementation_pr_number=implementation["number"],
                candidate_kind="pull_request" if pr else "commit_pr_mapping_unresolved",
                candidate_pr_number=number, candidate_github_pr_id=pr["id"] if pr else None,
                candidate_release_pr_row_ids=json.dumps(release_ids.get((tool, repo, number), [])),
                integration_sha=sha, first_parent_sha=commit["parents"][0],
                integration_at=timestamp, timestamp_source="GitHub merged_at" if pr else "Git committer time",
                overlapping_paths=json.dumps(matched, ensure_ascii=False),
                reference_evidence=json.dumps(related, ensure_ascii=False),
                classification=override[0], evidence=override[1],
                candidate_url=url, patch_url=url + "/files" if pr else url,
                supporting_url=override[2] if len(override) == 3 else None,
            ))
    return records, in_window


def write_csv(path, fields, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--cache", type=Path)
    source.add_argument("--snapshot", type=Path)
    parser.add_argument("--git-root", type=Path)
    parser.add_argument("--save-snapshot", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.cache and not args.git_root:
        parser.error("--cache requires --git-root for ancestry checks")
    if args.snapshot:
        with gzip.open(args.snapshot, "rt", encoding="utf-8") as stream:
            captures = json.load(stream)
    else:
        captures = {}
    packages, release_ids = release_metadata()
    judgments = read_json(HERE / "adjudications.json")
    cohort = [
        row for line in SEEDS.read_text(encoding="utf-8").splitlines()
        if (row := json.loads(line))["implementation_status"] == "confirmed"
    ]
    results, ledger, manifest = [], [], []
    for seed in cohort:
        repo = seed["repo_name"]
        key = repo.replace("/", "__")
        if args.cache:
            captures[repo] = read_json(args.cache / f"{key}.json")
        captured = captures[repo]
        assert captured["seed"]["spec_id"] == seed["spec_id"]
        impl = captured["implementation"]
        tool = seed["implementation_candidates"][0]["release_tool"]
        paths, task_paths, release_id = packages[(tool, repo, seed["change_dir"], impl["number"])]
        # Scope the shared 248-file Windows merge to paths named by this package.
        if repo == "BlackBeltTechnology/pi-agent-dashboard":
            paths = task_paths
        clone = args.git_root / key if args.git_root else None
        candidates, scanned = screen(
            captured, clone, paths, release_ids, judgments.get(repo, {}),
        )
        ledger.extend(candidates)
        pr_numbers = sorted({r["candidate_pr_number"] for r in candidates if r["candidate_pr_number"] is not None})
        positives = [r for r in candidates if r["classification"] == "confirmed"]
        possible = [r for r in candidates if r["classification"] == "possible"]
        with_no_pr = sum(r["candidate_pr_number"] is None for r in candidates)
        reviewed_set = SCOPED_REVIEWS.get(repo)
        complete = (
            seed["window_elapsed_at_cutoff"] and reviewed_set is not None
            and reviewed_set[0] == scanned and not possible and not with_no_pr
        )
        known = f"{len(candidates)} candidate records, including {with_no_pr} integrations with unresolved PR mapping."
        detail = reviewed_set[1] if complete else (
            "Full-window counting remains incomplete. The ledger preserves "
            "judgments and known confirmations."
        )
        results.append(dict(
            spec_id=seed["spec_id"], tool=tool, repo_name=repo, implementation_pr_number=impl["number"],
            implementation_pr_id=impl["id"], implementation_merge_sha=impl["merge_commit_sha"],
            observation_start=seed["candidate_window_start_at"],
            observation_end=seed["candidate_window_end_at"],
            window_complete=str(seed["window_elapsed_at_cutoff"]).lower(),
            candidate_fix_prs=json.dumps(pr_numbers),
            confirmed_fix_prs=json.dumps([r["candidate_pr_number"] for r in positives if r["candidate_pr_number"] is not None]),
            confirmed_fix_count=len(positives) if complete else None,
            possible_fix_count=len(possible) if complete else None,
            coverage_status="complete_for_pilot_screen" if complete else "partial",
            adjudication_notes=f"{known} {detail}",
        ))
        manifest.append(dict(
            spec_id=seed["spec_id"], tool=tool, repo_name=repo, implementation_pr_number=impl["number"],
            implementation_release_pr_row_id=release_id, implementation_url=impl["html_url"],
            base_branch=impl["base"], head_sha=seed["scanned_branch_head_sha"],
            cutoff=seed["collection_cutoff_at"], collected_at=captured["collected_at"],
            metadata_source=captured.get("metadata_source", "paginated REST PR list and timeline"),
            github_pr_records_with_sha=len(captured["pulls"]),
            github_merge_search_results=captured.get("search_prs_returned"),
            scanned_first_parent_integrations=scanned, tracked_paths=paths,
            implementation_timeline_events=captured["timeline"], linked_issue_events=captured.get("linked_issues", {}),
            reference_commit_pr_associations=captured.get("reference_associations", {}),
            candidate_records=len(candidates),
        ))

    keys = [(r["tool"], r["repo_name"], r["implementation_pr_number"]) for r in results]
    assert len(keys) == len(set(keys)) == 6
    assert {r["classification"] for r in ledger} <= {"confirmed", "possible", "unrelated"}
    for repo, decisions in judgments.items():
        for number, decision in decisions.items():
            if decision[0] == "confirmed":
                assert any(
                    r["repo_name"] == repo and str(r["candidate_pr_number"]) == number and r["classification"] == "confirmed"
                    for r in ledger
                ), (repo, number, "confirmed PR missing from discovery")
    args.output.mkdir(parents=True, exist_ok=True)
    write_csv(args.output / "pilot_results.csv", RESULT_FIELDS, results)
    write_csv(args.output / "candidate_ledger.csv", LEDGER_FIELDS, ledger)
    (args.output / "coverage_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )
    if args.save_snapshot:
        payload = json.dumps(captures, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        args.save_snapshot.write_bytes(gzip.compress(payload, mtime=0))


if __name__ == "__main__":
    main()
