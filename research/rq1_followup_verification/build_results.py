"""Reproduce the verification CSVs from the preserved stage-two ledger and reviewed evidence."""

import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime, timedelta
import gzip
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
STAGE_TWO = HERE.parent / "rq1_followup_stage2"
DECISIONS = {"confirmed", "unrelated", "ambiguous"}
EXTRA_COLUMNS = (
    "implementation_pr_id", "implementation_merge_sha", "implementation_url",
    "previous_classification", "reviewed_in_verification", "verified_pr_number",
    "verified_github_pr_id", "verified_pr_merge_sha", "verified_pr_merged_at",
    "pr_mapping_status", "deduplication_key", "candidate_subject", "reference_findings",
    "git_ancestry", "patch_regions", "verification_method", "justification",
    "additional_evidence_urls",
)


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as csv_file:
        return list(csv.DictReader(csv_file))


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def read_decisions():
    decisions = {}
    for raw_line in (HERE / "review_decisions.txt").read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("["):
            repo = line[1:-1]
            continue
        index, label, reason = line.split(" | ", 2)
        key = (repo, int(index))
        assert label in DECISIONS and key not in decisions
        decisions[key] = (label, reason)
    return decisions


def json_list(values):
    return json.dumps(values, ensure_ascii=False, separators=(",", ":"))


def timestamp(raw):
    return datetime.fromisoformat(raw)


def results(out_dir):
    earlier_specs = read_csv(STAGE_TWO / "pilot_results.csv")
    earlier_candidates = read_csv(STAGE_TWO / "candidate_ledger.csv")
    assert len(earlier_specs) == 6
    assert Counter(r["classification"] for r in earlier_candidates)["possible"] == 252
    with gzip.open(HERE / "review_evidence.json.gz", "rt", encoding="utf-8") as stream:
        evidence = {row["sha"]: row for row in json.load(stream)}
    assert len(evidence) == 252
    by_spec = {row["spec_id"]: row for row in earlier_specs}
    decisions = read_decisions()
    assert len(decisions) == len(evidence)

    reviewed = []
    for original in earlier_candidates:
        row = original.copy()
        row.update({key: "" for key in EXTRA_COLUMNS})
        spec = by_spec[row["spec_id"]]
        repo = row["repo_name"]
        sha = row["integration_sha"]
        number = row["candidate_pr_number"]
        same_pr = row["candidate_github_pr_id"]
        scope = f'{row["tool"]}|{repo}'
        prior = row["classification"]
        row.update(
            implementation_pr_id=spec["implementation_pr_id"],
            implementation_merge_sha=spec["implementation_merge_sha"],
            implementation_url=f'https://github.com/{repo}/pull/{row["implementation_pr_number"]}',
            previous_classification=prior,
            reviewed_in_verification="false",
            verified_pr_number=number,
            verified_github_pr_id=same_pr,
            verified_pr_merge_sha=sha if number else "",
            verified_pr_merged_at=row["integration_at"] if number else "",
            pr_mapping_status="stage_two_verified_merge_sha" if number else "unresolved",
            deduplication_key=f"{scope}|pr:{number}" if number else f"{scope}|commit:{sha}",
            verification_method="Stage-two adjudication retained",
            justification=row["evidence"],
        )
        if prior == "possible":
            audit = evidence[sha]
            assert audit["repo"] == repo and audit["implementation_sha"] == spec["implementation_merge_sha"]
            label, why = decisions[(repo, audit["review_index"])]
            pr = audit["pull"]
            if pr:
                number = str(pr["number"])
                row.update(
                    verified_pr_number=number,
                    verified_github_pr_id=pr["id"],
                    verified_pr_merge_sha=pr["merge_commit_sha"],
                    verified_pr_merged_at=pr["merged_at"],
                    deduplication_key=f"{scope}|pr:{number}",
                )
            row.update(
                classification=label,
                reviewed_in_verification="true",
                pr_mapping_status=audit["mapping_status"],
                candidate_subject=audit["subject"],
                reference_findings=json_list(audit["references"]),
                git_ancestry=audit["ancestry"],
                patch_regions=json_list(audit["regions"]),
                verification_method=audit["method"],
                justification=why,
                additional_evidence_urls=json_list(audit["urls"]),
                supporting_url=row["supporting_url"] or (audit["urls"][0] if audit["urls"] else ""),
            )
        assert timestamp(spec["observation_start"]) < timestamp(row["integration_at"]) <= timestamp(spec["observation_end"])
        if row["verified_pr_merged_at"]:
            assert timestamp(spec["observation_start"]) < timestamp(row["verified_pr_merged_at"]) <= timestamp(spec["observation_end"])
        assert row["classification"] in DECISIONS
        reviewed.append(row)

    specifications = []
    for spec in earlier_specs:
        assert timestamp(spec["observation_end"]) - timestamp(spec["observation_start"]) == timedelta(days=180)
        rows = [row for row in reviewed if row["spec_id"] == spec["spec_id"]]
        groups = defaultdict(list)
        for row in rows:
            groups[row["deduplication_key"]].append(row)
        group_labels = {}
        for key, group in groups.items():
            labels = {row["classification"] for row in group}
            # A member commit may be incidental to the PR's correction.
            if "confirmed" in labels:
                group_labels[key] = "confirmed"
            elif "ambiguous" in labels:
                group_labels[key] = "ambiguous"
            else:
                group_labels[key] = "unrelated"
        counts = Counter(group_labels.values())
        confirmed_rows = [row for row in rows if row["classification"] == "confirmed"]
        closed_screen = spec["coverage_status"] == "complete_for_pilot_screen"
        specifications.append(
            dict(
                spec_id=spec["spec_id"],
                tool=spec["tool"],
                repo_name=spec["repo_name"],
                implementation_pr_number=spec["implementation_pr_number"],
                implementation_pr_id=spec["implementation_pr_id"],
                implementation_merge_sha=spec["implementation_merge_sha"],
                observation_start=spec["observation_start"],
                observation_end=spec["observation_end"],
                window_complete=spec["window_complete"],
                candidate_record_count=len(rows),
                deduplicated_candidate_count=len(groups),
                confirmed_fix_prs=json_list(sorted({int(r["verified_pr_number"]) for r in confirmed_rows if r["verified_pr_number"]})),
                confirmed_fix_commit_shas=json_list(sorted({r["integration_sha"] for r in confirmed_rows if not r["verified_pr_number"]})),
                confirmed_fix_count=counts["confirmed"],
                unrelated_candidate_count=counts["unrelated"],
                ambiguous_candidate_count=counts["ambiguous"],
                full_window_confirmed_fix_count=counts["confirmed"] if closed_screen else None,
                coverage_status=spec["coverage_status"],
            )
        )
    assert sum(row["candidate_record_count"] for row in specifications) == len(reviewed) == 278
    out_dir.mkdir(parents=True, exist_ok=True)
    write_csv(out_dir / "candidate_verification.csv", reviewed)
    write_csv(out_dir / "per_specification_results.csv", specifications)
    print("Previously possible records", Counter(
        row["classification"] for row in reviewed if row["reviewed_in_verification"] == "true"
    ))
    print("All records", Counter(row["classification"] for row in reviewed))
    print("Deduplicated counts", {status: sum(row[column] for row in specifications) for status, column in (
        ("confirmed", "confirmed_fix_count"), ("unrelated", "unrelated_candidate_count"),
        ("ambiguous", "ambiguous_candidate_count"),
    )})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=HERE)
    results(parser.parse_args().output)
