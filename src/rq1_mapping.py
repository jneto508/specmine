"""Join calibrated OpenSpec bundles to release and upstream implementation evidence."""

from collections import defaultdict
import csv
import json
import re
from pathlib import PurePosixPath
from urllib.parse import urlencode

import duckdb

from rq1_github import FetchError, rest_commit, rest_pr, utc


def read_csv(path):
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def rows(db, sql, params=None):
    result = db.execute(sql, params or [])
    names = [col[0] for col in result.description]
    return [dict(zip(names, values)) for values in result.fetchall()]


def local_evidence(root, cohort):
    index = {}
    with duckdb.connect() as db:
        for table in (
            "spec_files", "spec_file_commits", "spec_links", "pull_requests", "pr_files",
            "openspec_artifact_files", "openspec_code_refs",
        ):
            path = (root / "data" / f"{table}.parquet").as_posix().replace("'", "''")
            db.execute(f"CREATE VIEW {table} AS SELECT * FROM read_parquet('{path}')")
        db.execute("CREATE TABLE focal(spec_id VARCHAR, repo_name VARCHAR, change_dir VARCHAR, path VARCHAR, scored_sha VARCHAR)")
        db.executemany("INSERT INTO focal VALUES (?, ?, ?, ?, ?)", [
            (s["spec_id"], s["repo_name"], s["change_dir"], path, sha)
            for s in cohort for path, sha in zip(s["source_paths"], s["artifact_content_shas"], strict=True)
        ])
        profile = rows(db, """
            SELECT rel, provenance, count(*) AS row_count, min(target) AS sample_first,
                   min(target) FILTER (WHERE regexp_matches(target, '^[0-9a-fA-F]{7,40}$')) AS sample_hex,
                   min(target) FILTER (WHERE contains(target, '#') AND NOT starts_with(target, '#')) AS sample_qualified,
                   max(target) AS sample_last
            FROM spec_links GROUP BY rel, provenance ORDER BY row_count DESC
        """)
        db.execute("""
            CREATE TEMP VIEW broad_matches AS
            SELECT f.spec_id, s.file_url_sha16, s.repo_name, s.file_path
            FROM focal f JOIN spec_files s ON f.repo_name=s.repo_name AND f.path=s.file_path
        """)
        queries = {
            "artifacts": """
                SELECT f.spec_id, f.path, a.kind, a.id AS artifact_id, a.content_sha, f.scored_sha,
                       a.fetch_status, a.n_tasks, a.fetched_at
                FROM focal f LEFT JOIN openspec_artifact_files a ON a.repo_name=f.repo_name AND a.file_path=f.path
            """,
            "refs": """
                SELECT f.spec_id, r.artifact_path, r.code_path, r.resolved_path, r.anchor_sha,
                       r.exists_at_anchor, r.task_done
                FROM focal f JOIN openspec_code_refs r ON f.repo_name=r.repo_name AND f.path=r.artifact_path
            """,
            "links": """
                SELECT b.spec_id, l.rel, l.target, l.provenance, b.file_url_sha16
                FROM broad_matches b JOIN spec_links l ON b.file_url_sha16=l.spec_url_sha16
            """,
            "spec_commits": """
                SELECT b.spec_id, c.file_path, c.commit_sha, c.committed_at, c.parents
                FROM broad_matches b JOIN spec_file_commits c ON b.file_url_sha16=c.file_url_sha16
            """,
            "release_seeds": """
                SELECT f.spec_id, p.tool, p.pr_number, p.id AS release_row_id, p.title, p.merged_at, p.base_branch,
                       p.touches_code, count(DISTINCT pf.file_path) AS exact_artifact_hits
                FROM focal f JOIN pr_files pf ON pf.repo_name=f.repo_name AND pf.file_path=f.path
                JOIN pull_requests p ON p.tool=pf.tool AND p.repo_name=pf.repo_name AND p.pr_number=pf.pr_number
                WHERE p.is_merged=1 GROUP BY ALL
            """,
            "repo_defaults": """
                SELECT f.spec_id, list(DISTINCT s.repo_default_branch ORDER BY s.repo_default_branch) AS branches
                FROM (SELECT DISTINCT spec_id, repo_name FROM focal) f
                JOIN spec_files s ON s.repo_name=f.repo_name WHERE s.repo_default_branch IS NOT NULL
                GROUP BY f.spec_id
            """,
        }
        for key, query in queries.items():
            grouped = defaultdict(list)
            for item in rows(db, query):
                grouped[item.pop("spec_id")].append(item)
            index[key] = grouped
    return index, profile


def source_file(path):
    if path.startswith(("openspec/", ".github/", "docs/", ".trellis/")):
        return False
    return PurePosixPath(path).suffix.lower() in {
        ".cs", ".cpp", ".c", ".h", ".hpp", ".go", ".rs", ".py", ".ts", ".tsx", ".js", ".jsx",
        ".mjs", ".cjs", ".vue", ".svelte", ".swift", ".kt", ".java", ".rb", ".php", ".html",
        ".css", ".scss", ".sql", ".sh", ".ps1", ".toml", ".yaml", ".yml", ".json", ".dart",
        ".gd", ".tres", ".ex", ".exs", ".csproj", ".mdx",
    }


def numbers_in(repo, text):
    """Return same-repo PR/issue references and bare numbers for later verification."""
    explicit = re.findall(rf"https://github\.com/{re.escape(repo)}/(pull|issues)/(\d+)\b", text or "", re.I)
    bare = re.findall(r"(?<![\w/#.-])#(\d+)\b", text or "")
    return sorted({int(number) for _, number in explicit} | {int(number) for number in bare})


def mapping_for(github, spec, index, verified_pilot, manual, cap):
    repo, key = spec["repo_name"], spec["spec_id"]
    origin_paths = set(spec["source_paths"])
    links = index["links"][key]
    artifacts = index["artifacts"][key]
    code_refs = index["refs"][key]
    resolved = {r["resolved_path"] for r in code_refs if r["exists_at_anchor"] and r["resolved_path"]}
    upstream_errors = []
    histories = []
    commits = {}
    by_pr = defaultdict(set)
    for record in index["release_seeds"][key]:
        by_pr[record["pr_number"]].add("SpecMine exact artifact-path co-change")
    for link in links:
        if link["rel"] == "pr":
            for number in numbers_in(repo, link["target"]):
                by_pr[number].add("typed same-repository SpecMine PR reference")
    # One exact tasks path per spec keeps initial REST effort proportional to the cohort.
    task_path = next((p for p in spec["source_paths"] if p.endswith("/tasks.md")), spec["source_paths"][0])
    history_rows = []
    rest_completed = False
    try:
        query = urlencode({"path": task_path, "per_page": 100})
        history_rows.extend(github.api_pages(f"repos/{repo}/commits?{query}", rest_commit, cap=cap))
        rest_completed = True
    except FetchError as error:
        upstream_errors.append(str(error))
    histories.append({"source": "REST exact artifact path", "path": task_path, "complete": rest_completed})
    for c in history_rows:
        commits[c["sha"]] = c | {"spec_paths_seen": [task_path]}
    if not commits:
        path = task_path if not rest_completed else spec["source_paths"][0]
        history = github.web_history(repo, path=path, cap=cap)
        histories.append({k: v for k, v in history.items() if k != "items"} | {"path": path})
        if history["error"]:
            upstream_errors.append(history["error"])
        for c in history["items"]:
            commits[c["sha"]] = c | {"spec_paths_seen": [path]}
    focus = sorted(commits.values(), key=lambda c: (c["committed_at"] or "", c["sha"]))
    # Bounded initial inspection retains the oldest and recent artifact revisions.
    focus = list({c["sha"]: c for c in focus[:3] + focus[-2:]}.values())
    for c in focus:
        subject = c["message"].split("\n", 1)[0]
        for match in re.finditer(r"\(#(\d+)\)|^Merge pull request #(\d+)", subject):
            by_pr[int(match[1] or match[2])].add(f"PR number in artifact commit {c['sha']}")
    if key in verified_pilot:
        for p in verified_pilot[key]["implementation_candidates"]:
            by_pr[p["pr_number"]].add("previously validated pilot mapping")
    for decision in manual:
        if decision.get("pr_number"):
            by_pr[int(decision["pr_number"])].add("manual implementation review")

    def enrich(entry, locator, sources):
        try:
            files = github.diff(repo, locator)
        except FetchError as error:
            upstream_errors.append(str(error))
            files = []
        paths = {f["path"] for f in files} | {f["previous_path"] for f in files if f["previous_path"]}
        focal = sorted(paths & origin_paths)
        matched = sorted(paths & resolved)
        code = sorted(f["path"] for f in files if source_file(f["path"]))
        folders = sorted({
            f["path"].rsplit("/", 1)[0] for f in files
            if f["path"].startswith("openspec/changes/") and f["path"].endswith("/proposal.md")
        })
        return entry | {
            "evidence_sources": sorted(sources),
            "matching_spec_paths": focal, "matching_task_paths": matched, "code_paths": code,
            "changed_spec_packages": folders, "changed_file_count": len(files),
            "changed_paths": sorted(paths),
            "artifact_statuses": {f["path"]: f["status"] for f in files if f["path"] in origin_paths},
        }

    hypotheses = []
    for number, sources in sorted(by_pr.items()):
        try:
            pr = github.web_pr(repo, number)
        except FetchError as error:
            upstream_errors.append(str(error))
            continue
        if pr["number"] != number or pr["state"] != "merged":
            continue
        hypotheses.append(enrich(pr | {"kind": "pr", "tool": "openspec"}, f"pull/{number}", sources))
    known_landed = {p["merge_sha"] for p in hypotheses}
    for c in focus:
        if c["sha"] in known_landed:
            continue
        try:
            details = github.web_commit(repo, c["sha"]) if c.get("parents") is None else {}
        except FetchError as error:
            upstream_errors.append(str(error))
            details = {}
        hypotheses.append(enrich(c | details | {"kind": "commit", "tool": "openspec"}, f"commit/{c['sha']}",
                                 ["exact scored-artifact path GitHub history"]))
    default = next((h["default_branch"] for h in histories if h.get("default_branch")), None)
    suggested = [p for p in hypotheses if p["matching_spec_paths"] and p["code_paths"]]
    accepted = []
    for decision in manual:
        matching = [
            p for p in hypotheses if (decision.get("pr_number") and str(p.get("number")) == decision["pr_number"])
            or (decision.get("commit_sha") and p.get("sha") == decision["commit_sha"])
        ]
        if len(matching) != 1:
            raise ValueError(f"Reviewed implementation is missing or ambiguous for {key}")
        pick = matching[0]
        if not (pick.get("merge_sha") if pick["kind"] == "pr" else pick.get("sha")):
            raise ValueError(f"Implementation SHA unavailable for {key}")
        if pick["kind"] == "commit":
            if not decision["branch"]:
                raise ValueError(f"A verified direct implementation requires its landed branch for {key}")
            try:
                association = list(github.api_pages(
                    f"repos/{repo}/commits/{pick['sha']}/pulls?per_page=100", rest_pr, cap=5,
                ))
            except FetchError as error:
                upstream_errors.append(str(error))
                continue
            if any(pr["merged_at"] for pr in association):
                upstream_errors.append(f"Reviewed direct anchor {pick['sha']} has a merged PR association")
                continue
        accepted.append(pick | {
            "review_evidence": decision["evidence"], "landed_branch": decision["branch"],
            "review_scope_paths": json.loads(decision["scope_paths"]) if decision.get("scope_paths") else [],
        })
    if key in verified_pilot and not manual:
        expected = verified_pilot[key]["implementation_candidates"][0]
        accepted = [
            p | {"review_evidence": verified_pilot[key]["implementation_evidence"], "landed_branch": p["base_branch"]}
            for p in hypotheses if p.get("github_pr_id") == expected["github_pr_id"]
            and p.get("merge_sha") == expected["merge_sha"] and p.get("merged_at") == expected["merged_at"]
        ]
    notes = (
        "Validated by reviewed implementation evidence." if accepted else
        "Co-change warrants review; the landed implementation is unresolved." if suggested else
        "No corroborated code co-change was available in the inspected artifact histories."
    )
    if len({p.get("landed_branch") or p.get("base_branch") for p in accepted}) > 1:
        accepted = []
        notes = "The proposed implementation episode spans branches and needs integration review."
    return {
        "spec_id": key, "repo_name": repo, "change_dir": spec["change_dir"], "source_paths": spec["source_paths"],
        "artifact_content_shas": spec["artifact_content_shas"], "artifacts": artifacts,
        "all_artifact_hashes_match": all(a["content_sha"] == a["scored_sha"] and a["content_sha"] for a in artifacts),
        "task_artifact_paths": sorted(a["path"] for a in artifacts if a["kind"] == "tasks.md"),
        "code_refs": code_refs, "resolved_code_paths": sorted(resolved), "explicit_links": links,
        "spec_file_commits": index["spec_commits"][key], "local_release_prs": index["release_seeds"][key],
        "repo_default_branch": default, "release_default_branch_values": index["repo_defaults"][key],
        "artifact_histories": histories, "implementation_candidates": hypotheses,
        "validated_implementation": accepted, "status": "validated" if accepted else ("ambiguous" if suggested else "unmatched"),
        "confidence": "reviewed" if accepted else ("candidate_only" if suggested else "unresolved"),
        "evidence_note": notes, "errors": upstream_errors,
    }
