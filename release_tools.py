#!/usr/bin/env python3
"""Audit the July 2026 release or restore the frozen grading inputs from Parquet."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parent
FROZEN = ROOT / "frozen"
KINDS = ("proposal.md", "design.md", "tasks.md")
AUDIT_FILES = ("openspec_artifact_files.parquet", "pr_files.parquet", "pull_requests.parquet")
EXPECTED = {
    "package_directories": 94092,
    "complete_core_packages": 78416,
    "complete_fetched_packages": 77907,
    "gradeable_bundles": 77882,
    "directory_candidate_pairs": 5126,
    "directory_candidate_packages": 4504,
    "directory_unique_package_pr_keys": 5125,
    "exact_candidate_pairs": 5049,
    "exact_candidate_packages": 4486,
}


def check_files(data, names, verify=True):
    manifest = {r["file"]: r for r in json.loads((FROZEN / "release_manifest.json").read_text(encoding="utf-8"))}
    for name in names:
        path = data / name
        if not path.is_file():
            raise FileNotFoundError(f"{path} is missing. Download the July 2026 Parquet release described in README.md.")
        if verify:
            with path.open("rb") as handle:
                value = hashlib.file_digest(handle, "sha256").hexdigest()
            if value != manifest[name]["sha256"]:
                raise ValueError(f"SHA-256 mismatch for {name}. See frozen/release_manifest.json.")


def audit(data):
    with duckdb.connect() as db:
        for name in AUDIT_FILES:
            db.read_parquet(str(data / name)).create_view(Path(name).stem)
        db.execute(r"""
            CREATE TEMP VIEW artifacts AS
            SELECT repo_name, regexp_replace(file_path, '/[^/]+$', '') AS change_dir,
                   kind, file_path, fetch_status, content
            FROM openspec_artifact_files;

            CREATE TEMP TABLE packages AS
            SELECT repo_name, change_dir,
              count(*) FILTER (WHERE kind = 'proposal.md') AS np,
              count(*) FILTER (WHERE kind = 'design.md') AS nd,
              count(*) FILTER (WHERE kind = 'tasks.md') AS nt,
              bool_and(fetch_status = 'done') AS fetched,
              count(*) FILTER (WHERE content IS NOT NULL AND length(content) > 0) AS populated
            FROM artifacts GROUP BY repo_name, change_dir;

            CREATE TEMP VIEW eligible AS
            SELECT repo_name, change_dir FROM packages
            WHERE np > 0 AND nd > 0 AND nt > 0 AND fetched;

            CREATE TEMP VIEW merged_code AS
            SELECT tool, repo_name, pr_number, title, created_at, merged_at, n_files,
                   n_spec_files, n_code_files, additions, deletions
            FROM pull_requests WHERE is_merged = 1 AND touches_code = 1;
        """)
        bases = db.execute("""
            SELECT count(*), count(*) FILTER (WHERE np>0 AND nd>0 AND nt>0),
                   count(*) FILTER (WHERE np>0 AND nd>0 AND nt>0 AND fetched),
                   count(*) FILTER (WHERE np=1 AND nd=1 AND nt=1 AND fetched AND populated>=3)
            FROM packages
        """).fetchone()
        pairs = db.execute("""
            WITH hits AS (
                SELECT DISTINCT e.repo_name, e.change_dir, pr.pr_number,
                       pr.title, pr.created_at, pr.merged_at, pr.n_files,
                       pr.n_spec_files, pr.n_code_files, pr.additions, pr.deletions
                FROM eligible e
                JOIN pr_files pf ON pf.repo_name=e.repo_name
                  AND (pf.file_path=e.change_dir OR starts_with(pf.file_path,e.change_dir||'/'))
                JOIN merged_code pr ON (pr.repo_name,pr.tool,pr.pr_number)=(pf.repo_name,pf.tool,pf.pr_number)
            )
            SELECT count(*), count(DISTINCT (repo_name,change_dir)), count(DISTINCT (repo_name,change_dir,pr_number)) FROM hits
        """).fetchone()
        exact = db.execute("""
            WITH hits AS (
                SELECT DISTINCT e.repo_name, e.change_dir, pr.pr_number
                FROM eligible e JOIN artifacts a USING(repo_name,change_dir)
                JOIN pr_files pf ON pf.repo_name=e.repo_name AND pf.file_path=a.file_path
                JOIN merged_code pr ON (pr.repo_name,pr.tool,pr.pr_number)=(pf.repo_name,pf.tool,pf.pr_number)
                WHERE a.kind IN ('proposal.md','design.md','tasks.md')
            )
            SELECT count(*), count(DISTINCT (repo_name,change_dir)) FROM hits
        """).fetchone()
    return dict(zip(EXPECTED, (*bases, *pairs, *exact), strict=True))


def unit_text(unit, by_artifact):
    parts = []
    for kind, path, digest in zip(KINDS, unit["source_paths"], unit["artifact_content_shas"], strict=True):
        key = (unit["repo_name"], path, digest)
        if key not in by_artifact:
            raise ValueError(f"Missing pinned artifact for {unit['spec_id']}: {path}")
        body = by_artifact[key]
        parts.append(f"===== {kind} ({path}) =====\n\n{body.strip()}")
    text = "\n\n".join(parts) + "\n"
    if hashlib.sha256(text.encode()).hexdigest() != unit["document_hash"]:
        raise ValueError(f"Bundle hash differs for {unit['spec_id']}")
    return text


def hydrate(data, output):
    earlier = {
        file: [json.loads(line) for line in (FROZEN / file).read_text(encoding="utf-8").splitlines()]
        for file in ("spec_units.jsonl", "spec_units_batch2.jsonl")
    }
    cohort = json.loads((FROZEN / "cohort.json").read_text(encoding="utf-8"))
    units = [*earlier["spec_units.jsonl"], *earlier["spec_units_batch2.jsonl"], *cohort["units"]]
    requested = set()
    for unit in units:
        requested.update((unit["repo_name"], p, h) for p, h in zip(
            unit["source_paths"], unit["artifact_content_shas"], strict=True))
    with duckdb.connect() as db:
        db.execute("CREATE TABLE pins(repo_name VARCHAR, file_path VARCHAR, content_sha VARCHAR)")
        db.executemany("INSERT INTO pins VALUES (?,?,?)", sorted(requested))
        matched = db.execute("""
            SELECT DISTINCT p.repo_name, p.file_path, p.content_sha, a.content
            FROM read_parquet(?) a JOIN pins p USING (repo_name,file_path,content_sha)
            WHERE a.content IS NOT NULL AND a.fetch_status = 'done'
        """, [str(data / "openspec_artifact_files.parquet")]).fetchall()
    by_artifact = {}
    for repo, path, digest, body in matched:
        key = (repo, path, digest)
        if key in by_artifact:
            raise ValueError(f"Multiple contents for immutable artifact {repo}:{path}")
        by_artifact[key] = body
    for unit in units:
        unit["text"] = unit_text(unit, by_artifact)
    output.mkdir(parents=True, exist_ok=True)
    for name, records in earlier.items():
        with (output / name).open("w", encoding="utf-8", newline="\n") as handle:
            for unit in records:
                handle.write(json.dumps(unit, ensure_ascii=False) + "\n")
    final = output / "live_final_pass"
    final.mkdir(exist_ok=True)
    (final / "cohort.json").write_text(json.dumps(cohort, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Restored {len(units)} records, including {len(cohort['units'])} final-pass bundles, with matching text hashes.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("audit", "hydrate"))
    parser.add_argument("--data", type=Path, default=ROOT / "data")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--skip-file-hashes", action="store_true",
                        help="Skip the upfront Parquet file hashes. Bundle hashes still apply to hydration.")
    args = parser.parse_args()
    names = AUDIT_FILES if args.phase == "audit" else AUDIT_FILES[:1]
    check_files(args.data.resolve(), names, not args.skip_file_hashes)
    if args.phase == "hydrate":
        hydrate(args.data.resolve(), (args.output or ROOT / "outputs").resolve())
    else:
        observed = audit(args.data.resolve())
        if observed != EXPECTED:
            raise ValueError(f"Release counts differ: {observed}. Expected {EXPECTED}.")
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(observed, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(observed, indent=2))


if __name__ == "__main__":
    main()

