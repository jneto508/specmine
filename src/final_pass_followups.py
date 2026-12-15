"""Read public GitHub history and keep follow-up candidates auditable."""

from collections import defaultdict
from datetime import timedelta
from functools import lru_cache
from pathlib import Path
from subprocess import TimeoutExpired
from urllib.parse import urlencode
import re

import duckdb

from benchmark_rq1_clones import git
from common import OUTPUTS, ROOT
from rq1_git_inventory import anchor_survey, cache_repository, git_text, scan_followups
from rq1_github import FetchError, rest_pr, stamp, utc
from rq1_mapping import read_csv, source_file


SHA = re.compile(r"[0-9a-f]{40}")
ERRORS = (RuntimeError, ValueError, KeyError, OSError, TimeoutExpired)
PRIOR_FIX_CUTOFF = utc("2026-12-11T19:50:00Z")


def reviewed_inputs(cache):
    # The joined ledger also carries earlier completed windows when D: is unavailable.
    latest = {r["spec_id"]: r for r in read_csv(OUTPUTS / "SpecMine_Grades_and_Followup_2026-12-14.csv")
              if r["implementation_sha"]}
    pairs = read_csv(OUTPUTS / "followup_fixed_order_2026-12-11/paired_results.csv")
    for row in pairs:
        key = row["spec_id"]
        record = latest.setdefault(key, {})
        record.update(implementation_sha=row["implementation_sha"], target_branch=row["target_branch"],
                      window_end_utc=row["window_end_utc"], full_180_day_fix_count=row["full_window_fix_count"],
                      verified_fix_ids=" | ".join(row["verified_fix_ids"].split()))
    for item in read_csv(cache / "spec_status.csv") if cache else []:
        if item["implementation_landed_sha"]:
            row = latest.setdefault(item["spec_id"], {})
            row.setdefault("implementation_sha", item["implementation_landed_sha"])
            row.setdefault("target_branch", item["target_branch"])
            if row["implementation_sha"] == item["implementation_landed_sha"]:
                row["window_start_utc"] = item["observation_start"]
                row["implementation_pr_number"] = item["implementation_pr_number"]
    return latest


def completed_review(prior, cutoff):
    return (prior.get("full_180_day_fix_count") not in (None, "")
            and utc(prior["window_end_utc"]) <= cutoff)


def release_code_paths(units):
    files = [(u["spec_id"], u["repo_name"], path) for u in units for path in u["source_paths"]]
    result = defaultdict(set)
    with duckdb.connect() as db:
        db.execute("CREATE TABLE focal(spec_id VARCHAR, repo VARCHAR, path VARCHAR)")
        db.executemany("INSERT INTO focal VALUES (?, ?, ?)", files)
        for spec_id, path in db.execute("""
            SELECT DISTINCT f.spec_id, r.resolved_path
            FROM focal f JOIN read_parquet(?) r
            ON f.repo = r.repo_name AND f.path = r.artifact_path
            WHERE r.exists_at_anchor = 1 AND r.resolved_path IS NOT NULL
        """, [str(ROOT / "data/openspec_code_refs.parquet")]).fetchall():
            if source_file(path):
                result[spec_id].add(path)
    return result


def pr_inventory(github, repo, branch, page_cap):
    query = urlencode({"state": "closed", "per_page": 100, "base": branch,
                       "sort": "created", "direction": "desc"})
    prs, error = {}, ""
    try:
        for pr in github.api_pages(f"repos/{repo}/pulls?{query}", rest_pr, cap=page_cap):
            if pr["merged_at"] and pr["merge_sha"] and pr["base_branch"] == branch:
                prs[(repo.casefold(), pr["merge_sha"])] = {**pr, "body": pr.get("body") or ""}
    except FetchError as exc:
        error = str(exc)
    return prs, error


def inferred_anchor(suggestions, primary, change_dir):
    """Require a unique co-change with task or feature-name corroboration."""
    stem = re.sub(r"^\d{4}-\d\d-\d\d-", "", change_dir.rsplit("/", 1)[-1])
    label = re.sub(r"[^\w]+", " ", stem.lower()).strip()
    code_changes = [s for s in suggestions if s["anchor_signal"] != "artifact_only" and not s["artifact_rename"]]
    strong = []
    for change in code_changes:
        subject = re.sub(r"[^\w]+", " ", change["subject"].lower()).strip()
        if change["matched_task_paths"] or (len(label.split()) >= 2 and f" {label} " in f" {subject} "):
            strong.append(change)
    if len({s["integration_sha"] for s in strong}) != 1:
        return None
    return next((s for s in strong if s["branch"] == primary), strong[0])


def current_repository(cache, repo_name):
    repo = cache_repository(cache, repo_name)
    if repo["status"] != "cached":
        return repo
    clone = repo["clone_path"]
    # Use the isolated study clone. Refresh branches and read the public default.
    git(["-C", clone, "fetch", "--no-tags", "--filter=blob:none", "origin",
         "+refs/heads/*:refs/heads/*"], 180)
    if git_text(clone, "rev-parse", "--is-shallow-repository") != "false":
        raise ValueError("Git history is shallow")
    fetched = dict(line.split("\t", 1) for line in git_text(
        clone, "for-each-ref", "--format=%(refname:short)%09%(objectname)", "refs/heads"
    ).splitlines())
    remote = git_text(clone, "ls-remote", "--symref", "origin", "HEAD", "refs/heads/*", timeout=30)
    remote_heads = {ref.removeprefix("refs/heads/"): sha for sha, ref in
                    (line.split("\t", 1) for line in remote.splitlines()) if ref.startswith("refs/heads/")}
    repo["heads"] = {branch: sha for branch, sha in remote_heads.items() if fetched.get(branch) == sha}
    branches = [line.split("\t", 1)[0].removeprefix("ref: refs/heads/")
                for line in remote.splitlines() if line.startswith("ref: refs/heads/")]
    if branches and branches[0] in repo["heads"]:
        repo["default_branch"] = branches[0]
    elif repo["default_branch"] not in repo["heads"]:
        raise ValueError("Default branch moved during fetch; retry repository")
    return repo


def inspect_spec(unit, repo, cutoff, get_prs, paths, prior, override):
    sid, name = unit["spec_id"], unit["repo_name"]
    if completed_review(prior, cutoff) and not override:
        return {"followup_status": "reused_completed_window",
                "implementation_status": "reviewed", "implementation_landed_sha": prior["implementation_sha"],
                "target_branch": prior["target_branch"], "observation_start": prior.get("window_start_utc"),
                "observation_end": prior["window_end_utc"], "full_window_fix_count": int(prior["full_180_day_fix_count"]),
                "verified_fix_ids": prior["verified_fix_ids"].split(" | ") if prior["verified_fix_ids"] else [],
                "window_elapsed_at_cutoff": True, "candidate_rows": [], "implementation_candidates": []}
    if repo.get("status") != "cached":
        return {"followup_status": "repository_unavailable", "scan_error": repo.get("error")}
    clone, primary, heads = Path(repo["clone_path"]), repo["default_branch"], repo["heads"]
    mapping = {**unit, "resolved_code_paths": sorted(paths), "validated_implementation": []}
    preferred = override or prior
    suggestions = []
    if preferred.get("implementation_sha"):
        anchor, branch = preferred["implementation_sha"], preferred["target_branch"]
        source = "reviewed"
    else:
        for branch in dict.fromkeys((primary, "main", "master", "develop", "dev")):
            if branch in heads:
                suggestions.extend(anchor_survey(mapping, clone, branch, heads[branch], {}, include_legacy=True))
        selection = inferred_anchor(suggestions, primary, unit["change_dir"])
        if not selection:
            return {"followup_status": "implementation_review_pending" if suggestions else "implementation_not_found",
                    "implementation_status": "unresolved", "implementation_candidates": suggestions}
        anchor, branch = selection["integration_sha"], selection["branch"]
        source = "inferred"
    if not SHA.fullmatch(anchor) or branch not in heads:
        raise ValueError("Implementation SHA or public base branch is invalid or unavailable")
    chain = set(git_text(clone, "rev-list", "--first-parent", heads[branch], timeout=90).splitlines())
    if anchor not in chain:
        raise ValueError("Implementation is absent from the observed first-parent branch")
    prs, error = get_prs(branch)
    pr = prs.get((name.casefold(), anchor))
    git_date = git_text(clone, "show", "-s", "--format=%cI", anchor)
    known_at = preferred.get("window_start_utc")
    if not known_at and preferred.get("window_end_utc"):
        known_at = stamp(utc(preferred["window_end_utc"]) - timedelta(days=180))
    landed_at = (pr or {}).get("merged_at") or known_at or git_date
    if utc(landed_at) >= cutoff:
        return {"followup_status": "implementation_at_or_after_cutoff", "implementation_status": source,
                "implementation_landed_sha": anchor, "target_branch": branch, "implementation_candidates": suggestions}
    parent = git_text(clone, "rev-parse", f"{anchor}^1")
    changed = git_text(clone, "diff", "--no-ext-diff", "--no-textconv", "--name-only", "-z",
                       parent, anchor, "--").split("\0")
    code = sorted({p for p in changed if source_file(p)})
    if not code:
        raise ValueError("Implementation has no changed source paths")
    implementation = {"kind": "commit", "tool": "openspec", "sha": anchor, "committed_at": landed_at,
                      "landed_branch": branch, "code_paths": code, "matching_task_paths": sorted(paths.intersection(code))}
    if pr:
        implementation.update(pr, kind="pr")
    elif preferred.get("implementation_pr_number"):
        implementation["number"] = int(preferred["implementation_pr_number"])
    mapping["validated_implementation"] = [implementation]
    row, candidates = scan_followups(mapping, clone, repo, cutoff, prs, {}, include_all_overlaps=True)
    start, stop = utc(row["observation_start"]), utc(row["observed_through"])
    unmatched = sorted(p["number"] for (_, sha), p in prs.items()
                       if start < utc(p["merged_at"]) <= stop and sha not in chain)
    prior_ids = (prior.get("verified_fix_ids", "").split(" | ")
                 if prior.get("implementation_sha") == anchor and cutoff >= PRIOR_FIX_CUTOFF else [])
    prior_ids = [x for x in prior_ids if x]
    state = "candidate_review_pending" if candidates else "no_candidates_in_screen"
    if not row["window_elapsed_at_cutoff"]:
        state = "window_in_progress"
    return {**row, "followup_status": state, "implementation_status": source,
            "implementation_candidates": suggestions, "candidate_rows": candidates, "clone_path": str(clone),
            "verified_fix_ids": prior_ids, "pr_inventory_complete": not error, "pr_inventory_error": error,
            "unmatched_pr_numbers": unmatched,
            "implementation_date_source": "GitHub merged PR" if pr else "prior review" if known_at else "Git committer time"}


def inspect_repository(cache, github, specs, cutoff, path_map, prior, overrides, page_cap):
    name = specs[0]["repo_name"]
    repo = {}
    if any(not completed_review(prior.get(u["spec_id"], {}), cutoff) or u["spec_id"] in overrides for u in specs):
        try:
            repo = current_repository(cache, name)
        except ERRORS as error:
            repo = {"status": "unavailable", "error": str(error)[-1000:]}

    @lru_cache(maxsize=None)
    def get_prs(branch):
        return pr_inventory(github, name, branch, page_cap)

    for unit in specs:
        sid = unit["spec_id"]
        try:
            result = inspect_spec(unit, repo, cutoff, get_prs, path_map[sid], prior.get(sid, {}), overrides.get(sid))
        except ERRORS as error:
            result = {"followup_status": "history_scan_blocked", "scan_error": str(error)[-1000:]}
        yield sid, result
