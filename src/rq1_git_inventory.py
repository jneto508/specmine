"""Cache Git history for the scored RQ1 cohort and index observable fixes."""

from argparse import ArgumentParser
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from time import perf_counter

from benchmark_rq1_clones import COHORT_RUN, git, integrate_single_commit, path_records
from followup_fix_detection import ROOT, SCORES, SCORE_COLUMNS, write_csv, write_json
from rq1_github import stamp, utc
from rq1_mapping import numbers_in, read_csv, source_file
from rq1_outputs import scope_for


CORRECTIVE = re.compile(r"\b(fix(?:es|ed)?|bugs?|regression|repair(?:ed)?|revert(?:s|ed)?|workaround|hotfix)\b", re.I)
BUG_MARKER = re.compile(r"^\s*(?:fix|bugfix|hotfix|revert)(?:\b|:)|\bregression\b|\[修复\]", re.I)
PR_HINT = re.compile(r"^Merge pull request #(\d+)\b|\(#(\d+)\)\s*$")
TEST_PATH = re.compile(r"(^|/)(tests?|__tests__|spec)/|(_test\.|\.test\.|\.spec\.)", re.I)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def repository_path(root, repo):
    if not re.fullmatch(r"[A-Za-z0-9_][\w.-]*/[A-Za-z0-9_][\w.-]*", repo, re.ASCII):
        raise ValueError(f"Invalid GitHub repository name {repo!r}")
    owner, name = repo.split("/")
    return root / "repositories" / owner / f"{name}.git"


def git_text(path, *args, timeout=45):
    return git(["-C", str(path), *args], timeout)[0].decode("utf-8", "replace").strip("\n")


def cache_repository(root, repo):
    start = perf_counter()
    path = repository_path(root, repo)
    path.parent.mkdir(parents=True, exist_ok=True)
    url = f"https://github.com/{repo}.git"
    result = {"repo_name": repo, "clone_path": str(path), "url": url}
    try:
        if not path.exists():
            with tempfile.TemporaryDirectory(prefix="clone-", dir=root / "scratch") as workspace:
                temp = Path(workspace) / "repo.git"
                _, stderr = git(["clone", "--bare", "--no-tags", "--filter=blob:none", "--", url, str(temp)], 150)
                result["filter_warning"] = "filtering not recognized" in stderr.lower()
                temp.rename(path)
        if git_text(path, "config", "--get", "remote.origin.url").casefold() != url.casefold():
            raise ValueError("Existing clone origin differs from the intended repository")
        head = git_text(path, "symbolic-ref", "HEAD").removeprefix("refs/heads/")
        refs = {}
        for line in git_text(path, "for-each-ref", "--format=%(refname:short)%09%(objectname)", "refs/heads").splitlines():
            branch, sha = line.split("\t", 1)
            refs[branch] = sha
        if head not in refs:
            raise ValueError("Default branch head was not fetched")
        result.update(status="cached", default_branch=head, heads=refs,
                      bytes=sum(file.stat().st_size for file in path.rglob("*") if file.is_file()))
    except (RuntimeError, ValueError, OSError, subprocess.TimeoutExpired) as error:
        result.update(status="unavailable", error=str(error)[-900:])
    return {**result, "seconds": round(perf_counter() - start, 2)}


def cache_all(root, mappings, workers):
    repo_names = sorted({m["repo_name"] for m in mappings}, key=str.casefold)
    results = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        pending = {pool.submit(cache_repository, root, repo): repo for repo in repo_names}
        for i, future in enumerate(as_completed(pending), 1):
            result = future.result()
            repo = pending[future]
            results[repo] = result
            write_json(root / "repository_manifest.json", results)
            print(f"Git {i}/{len(repo_names)} {repo} {result['status']} ({result['seconds']}s)", flush=True)
    return results


def setup(root):
    if root.anchor.casefold() != "d:\\" or root == Path(root.anchor):
        raise ValueError("Use a workspace folder on the D: drive")
    for directory in (root, root / "scratch"):
        directory.mkdir(parents=True, exist_ok=True)
    os.environ["TMP"] = os.environ["TEMP"] = str(root / "scratch")


def history(clone, revision, paths=()):
    raw, _ = git([
        "-C", str(clone), "--literal-pathspecs", "log", "--first-parent", "--full-history",
        "--diff-merges=first-parent", "--find-renames=100%", "-r", "--name-status", "-z",
        "--format=%x1e%H%x09%P%x09%cI%x09%B%x00", revision, "--", *paths,
    ], 150)
    for record in reversed(raw.decode("utf-8", "replace").split("\x1e")[1:]):
        header, _, details = record.partition("\x00")
        sha, parents, date, message = header.rstrip("\n").split("\t", 3)
        changes = list(path_records(details))
        yield {
            "sha": sha, "parents": parents.split(), "git_date": date, "message": message,
            "subject": message.partition("\n")[0].strip(), "changes": changes,
            "paths": {p for _, old, new in changes for p in (old, new) if p},
        }


def artifact_locations(mapping, *, include_legacy=False):
    change = mapping["change_dir"]
    paths = [change]
    if "/archive/" in change:
        parent, _, package = change.partition("/archive/")
        name = re.sub(r"^\d{4}-\d{2}-\d{2}-", "", package)
        if name != package or include_legacy:
            active = f"{parent}/changes" if include_legacy and parent == "openspec" else parent
            paths.append(f"{active}/{name}")
    return paths


def anchor_survey(mapping, clone, branch, head, prs, *, include_legacy=False):
    roots = artifact_locations(mapping, include_legacy=include_legacy)
    scopes = set(mapping["resolved_code_paths"])
    rows = []
    for change in history(clone, head, roots):
        if not change["parents"]:
            continue
        parent = change["parents"][0]
        raw, _ = git(["-C", str(clone), "diff", "--name-status", "-z", "-r", "--find-renames=100%",
                      parent, change["sha"], "--"], 35)
        records = list(path_records(raw.decode("utf-8", "replace")))
        paths = {p for _, old, new in records for p in (old, new) if p}
        code = sorted(p for p in paths if source_file(p))
        edits = sorted(p for p in change["paths"] if any(p.startswith(root + "/") for root in roots))
        overlap = sorted(paths & scopes)
        if overlap:
            classification = "task_path_cochange"
        elif code:
            classification = "artifact_and_code_cochange"
        else:
            classification = "artifact_only"
        pr = prs.get((mapping["repo_name"].casefold(), change["sha"]), {})
        rows.append({
            "spec_id": mapping["spec_id"], "repo_name": mapping["repo_name"], "branch": branch,
            "branch_head": head, "integration_sha": change["sha"], "parent_sha": parent,
            "landed_at": pr.get("merged_at") or stamp(utc(change["git_date"])),
            "verified_pr_number": pr.get("number"), "verified_github_pr_id": pr.get("github_pr_id"),
            "anchor_signal": classification, "subject": change["subject"], "artifact_paths": edits,
            "matched_task_paths": overlap, "changed_source_paths": code, "changed_path_count": len(paths),
            "artifact_rename": any(s.startswith("R") and new in edits for s, old, new in records),
        })
    return rows


def resolve_anchor(mapping, clone, repo):
    p = mapping["validated_implementation"][0]
    original = p["merge_sha"] if p["kind"] == "pr" else p["sha"]
    original_time = utc(p["merged_at"] if p["kind"] == "pr" else p["committed_at"])
    branch = p.get("landed_branch") or p.get("base_branch") or repo["default_branch"]
    head = repo["heads"][branch]
    chain = git_text(clone, "rev-list", "--first-parent", "--reverse", head).splitlines()
    if original in chain:
        return p, original, original, original_time, branch, head
    if p["kind"] != "commit":
        raise ValueError("Verified PR merge SHA is absent from the named branch first-parent chain")
    anchor, at = integrate_single_commit(clone, original, chain)
    return p, original, anchor, at, branch, head


def scan_followups(mapping, clone, repo, cutoff, prs, verified, *, include_all_overlaps=False):
    p, original, anchor, start, branch, head = resolve_anchor(mapping, clone, repo)
    end = start + timedelta(days=180)
    stop = min(cutoff, end)
    parent = git_text(clone, "rev-parse", f"{anchor}^")
    code = {f for f in git_text(clone, "diff", "--name-only", "-z", parent, anchor, "--").split("\0") if source_file(f)}
    focal = scope_for(mapping)
    initial_count = len(focal)
    # A manually scoped change within a larger PR retains its reviewed file scope.
    if not focal:
        focal = set(code)
    reference_numbers = set(numbers_in(mapping["repo_name"], p.get("body") or p.get("message") or ""))
    reference_numbers.discard(p.get("number"))
    candidate_rows = []
    count = 0
    repo_key = mapping["repo_name"].casefold()
    for change in history(clone, f"{anchor}..{head}"):
        sha, paths = change["sha"], change["paths"]
        matching = sorted(paths & focal)
        broadened = sorted(paths & code - focal)
        for status, old, new in change["changes"]:
            if status.startswith("R"):
                for tracked in (focal, code):
                    if old in tracked:
                        tracked.remove(old)
                        tracked.add(new)
        metadata = prs.get((repo_key, sha), {})
        key = (mapping["spec_id"], sha)
        decision = verified.get(key, {})
        later = utc(metadata.get("merged_at") or decision.get("landed_at") or change["git_date"])
        if not start < later <= stop:
            continue
        count += 1
        pr_hint = PR_HINT.search(change["subject"])
        hint = next((g for g in pr_hint.groups() if g), None) if pr_hint else None
        references = f"{change['message']}\n{metadata.get('title', '')}\n{metadata.get('body', '')}"
        numbers = set(numbers_in(mapping["repo_name"], references))
        if hint:
            numbers.discard(int(hint))
        explicit = bool(p.get("number") in numbers or any(sha[:12] in references for sha in {original, anchor}))
        shared = sorted(reference_numbers & numbers)
        corrective = bool(CORRECTIVE.search(change["subject"]) or BUG_MARKER.search(metadata.get("title", "")))
        buglike = bool(BUG_MARKER.search(change["subject"]) or BUG_MARKER.search(metadata.get("title", "")))
        if key in verified or explicit:
            tier = "1_attribution_reference_or_prior_evidence"
        elif (matching or broadened) and (corrective or shared):
            tier = "2_scope_and_corrective_signal"
        elif matching or (include_all_overlaps and broadened):
            tier = "3_focal_scope"
        elif buglike:
            tier = "4_disjoint_corrective_signal"
        else:
            continue
        candidate_rows.append({
            "spec_id": mapping["spec_id"], "tool": p["tool"], "repo_name": mapping["repo_name"],
            "implementation_pr_number": p.get("number"), "implementation_sha": anchor,
            "candidate_sha": sha, "candidate_parent_sha": change["parents"][0],
            "candidate_landed_at": stamp(later),
            "verified_candidate_pr_number": metadata.get("number") or decision.get("candidate_pr_number"),
            "verified_candidate_github_pr_id": metadata.get("github_pr_id") or decision.get("candidate_github_pr_id"),
            "candidate_pr_number_hint": hint, "subject": change["subject"], "priority": tier,
            "original_implementation_reference": explicit, "shared_reference_numbers": shared,
            "focal_path_overlap": matching, "other_implementation_path_overlap": broadened,
            "changed_test_paths": sorted(p for p in paths if TEST_PATH.search(p)),
            "all_changed_paths": sorted(paths), "corrective_signal": corrective,
            "review_status": decision.get("classification") or "needs_review",
            "verified_fix_identity": decision.get("verified_fix_identity"),
            "verification_method": decision.get("method") or decision.get("verification_method"),
            "justification": decision.get("justification"),
            "evidence_urls": decision.get("evidence_urls") or [f"https://github.com/{mapping['repo_name']}/commit/{sha}"],
        })
    fix_ids = sorted({r["verified_fix_identity"] for r in candidate_rows
                      if r["review_status"] == "confirmed" and r["verified_fix_identity"]})
    row = {
        "coverage_status": "target_branch_screened", "implementation_pr_number": p.get("number"),
        "implementation_github_pr_id": p.get("github_pr_id"), "implementation_original_sha": original,
        "implementation_landed_sha": anchor, "target_branch": branch, "pinned_branch_head": head,
        "observation_start": stamp(start), "observation_end": stamp(end), "observed_through": stamp(stop),
        "window_elapsed_at_cutoff": end <= cutoff, "initial_focal_scope_paths": initial_count,
        "first_parent_integrations_in_window": count, "candidate_count": len(candidate_rows),
        "verified_fix_ids": fix_ids, "verified_fix_count_lower_bound": len(fix_ids) or None,
    }
    return row, candidate_rows


def review_inputs(root):
    previous = ROOT / "outputs/rq1_clone_review_2026-11-16"
    prs = {(r["repo_name"].casefold(), r["merge_sha"]): r for r in read_csv(COHORT_RUN / "repository_pr_inventory.csv") if r["merge_sha"]}
    verified = {(r["spec_id"], r["candidate_sha"]): r for r in read_json(previous / "independent_adjudications.json")}
    for r in read_csv(COHORT_RUN / "verified_followup_fixes.csv"):
        if r["classification"] == "confirmed":
            identity = f"pr:{r['pr_number']}" if r["pr_number"] else f"commit:{r['integration_sha']}"
            verified[(r["focal_change_id"], r["integration_sha"])] = {
                **r, "verified_fix_identity": identity, "candidate_pr_number": r["pr_number"],
                "candidate_github_pr_id": r["github_pr_id"], "evidence_urls": [r["url"]],
            }
    extra = root / "independent_adjudications.json"
    if extra.exists():
        verified.update({(r["spec_id"], r["candidate_sha"]): r for r in read_json(extra)})
    return prs, verified


def scan_all(root, mappings, workers, cutoff, scores_path=SCORES):
    repos = read_json(root / "repository_manifest.json")
    prs, verified = review_inputs(root)
    scores = {r["spec_id"]: r for r in read_csv(scores_path)}
    extra_anchors = root / "reviewed_implementation_links.json"
    reviewed = {r["spec_id"]: r for r in read_json(extra_anchors)} if extra_anchors.exists() else {}

    def inspect(m):
        repo = repos.get(m["repo_name"], {})
        result = {
            "spec_id": m["spec_id"], "tool": "openspec", "repo_name": m["repo_name"],
            "change_dir": m["change_dir"], "prior_mapping_status": m["status"],
            **{k: scores[m["spec_id"]][k] for k in SCORE_COLUMNS[:4]},
            "coverage_status": "repository_unavailable", "full_window_fix_count": None,
        }
        review = reviewed.get(m["spec_id"])
        if review:
            if review["repo_name"] != m["repo_name"] or m["validated_implementation"]:
                raise ValueError(f"New anchor overlaps an existing mapping or repository for {m['spec_id']}")
            m = {**m, "validated_implementation": [review["implementation"]]}
            result.update(implementation_review_source="D-drive Git anchor review",
                          implementation_review_evidence=review["justification"])
        candidates, anchors = [], []
        if repo.get("status") != "cached":
            return {**result, "detail": repo.get("error")}, anchors, candidates
        clone = Path(repo["clone_path"])
        try:
            if len(m["validated_implementation"]) == 1:
                row, candidates = scan_followups(m, clone, repo, cutoff, prs, verified)
                result.update(row)
            else:
                default = repo["default_branch"]
                branches = [b for b in (default, "main", "master", "develop", "dev") if b in repo["heads"]]
                tips = set()
                for branch in dict.fromkeys(branches):
                    tip = repo["heads"][branch]
                    if tip in tips:
                        continue
                    tips.add(tip)
                    anchors.extend(anchor_survey(m, clone, branch, tip, prs))
                result.update(coverage_status="implementation_review_pending", artifact_integrations=len({a["integration_sha"] for a in anchors}),
                              task_path_cochanges=len({a["integration_sha"] for a in anchors if a["anchor_signal"] == "task_path_cochange"}),
                              source_cochanges=len({a["integration_sha"] for a in anchors if a["anchor_signal"] != "artifact_only"}),
                              artifact_branches=list(dict.fromkeys(branches)))
                if not anchors:
                    all_ref_artifacts = git_text(clone, "--literal-pathspecs", "log", "--all", "--full-history",
                                                 "--format=%H", "--", *artifact_locations(m)).splitlines()
                    result["artifact_commits_on_any_cached_branch"] = len(set(all_ref_artifacts))
                    result["artifact_commit_examples"] = list(dict.fromkeys(all_ref_artifacts))[:8]
        except (RuntimeError, ValueError, OSError, KeyError, subprocess.TimeoutExpired) as error:
            result.update(coverage_status="history_scan_blocked", detail=str(error)[-900:])
        return result, anchors, candidates

    results, anchor_rows, candidate_rows = [], [], []
    start = perf_counter()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        pending = [pool.submit(inspect, item) for item in mappings]
        for future in as_completed(pending):
            result, anchors, candidates = future.result()
            results.append(result)
            anchor_rows.extend(anchors)
            candidate_rows.extend(candidates)
            print(f"Scan {len(results)}/{len(mappings)} {result['repo_name']} {result['coverage_status']} "
                  f"anchors={len(anchors)} candidates={len(candidates)}", flush=True)
    write_csv(root / "spec_status.csv", sorted(results, key=lambda r: r["spec_id"]))
    anchor_rows.sort(key=lambda r: (r["spec_id"], r["landed_at"], r["branch"]))
    candidate_rows.sort(key=lambda r: (r["priority"], r["spec_id"], r["candidate_landed_at"]))
    export_ledger(root, "implementation_evidence", anchor_rows)
    export_ledger(root, "followup_candidates", candidate_rows)
    write_json(root / "scan_summary.json", {
        "observation_cutoff": stamp(cutoff), "seconds": round(perf_counter() - start, 2),
        "spec_status": dict(Counter(r["coverage_status"] for r in results)),
        "candidate_priorities": dict(Counter(r["priority"] for r in candidate_rows)),
        "candidate_status": dict(Counter(r["review_status"] for r in candidate_rows)),
        "implementation_cochanges": dict(Counter(r["anchor_signal"] for r in anchor_rows)),
    })


def export_ledger(root, name, rows):
    write_json(root / f"{name}.json", rows)
    previews = []
    for row in rows:
        result = row.copy()
        for key, value in row.items():
            if isinstance(value, list) and len(json.dumps(value, ensure_ascii=False)) > 24_000:
                result[key] = value[:25]
                result[f"{key}_preview_total"] = len(value)
        previews.append(result)
    write_csv(root / f"{name}.csv", previews)


def pack_evidence(root, workers, per_spec):
    repos = read_json(root / "repository_manifest.json")
    statuses = {r["spec_id"]: r for r in read_csv(root / "spec_status.csv")}
    cards = root / "evidence"
    cards.mkdir(exist_ok=True)
    shortlist = []
    ranked = Counter()
    candidates = sorted(read_json(root / "followup_candidates.json"), key=lambda r: (
        r["priority"], not r["original_implementation_reference"], not r["subject"].lower().startswith("revert"),
        not bool(r["changed_test_paths"]), len(r["all_changed_paths"]), r["candidate_landed_at"], r["candidate_sha"],
    ))
    for candidate in candidates:
        if candidate["review_status"] != "needs_review" or not candidate["priority"].startswith(("1", "2", "3")):
            continue
        spec = candidate["spec_id"]
        if ranked[spec] < per_spec:
            shortlist.append(candidate)
            ranked[spec] += 1

    def create_card(candidate):
        spec = candidate["spec_id"]
        sha = candidate["candidate_sha"]
        clone = Path(repos[candidate["repo_name"]]["clone_path"])
        implementation = candidate["implementation_sha"]
        path = cards / f"{spec}_{sha}.json"
        try:
            previous = git_text(clone, "rev-parse", f"{implementation}^")
            overlap = candidate["focal_path_overlap"] or candidate["other_implementation_path_overlap"]
            code = [p for p in candidate["all_changed_paths"] if source_file(p)]
            ordered = list(dict.fromkeys(
                [p for p in overlap if not TEST_PATH.search(p)]
                + [p for p in candidate["changed_test_paths"] if source_file(p)]
                + overlap + code
            ))[:5]
            diff = ["--literal-pathspecs", "diff", "--no-ext-diff", "--no-textconv", "--no-color", "-U5"]
            files = []
            # Keep paths in separate sections so a large file does not push out its regression tests.
            for file in ordered:
                a = git_text(clone, *diff, previous, implementation, "--", file, timeout=35)
                b = git_text(clone, *diff, candidate["candidate_parent_sha"], sha, "--", file, timeout=35)
                files.append({"path": file, "implementation_diff": a, "candidate_diff": b})
            write_json(path, {
                "candidate": candidate,
                "implementation_parent_sha": previous,
                "pinned_branch_head": statuses[spec]["pinned_branch_head"],
                "implementation_message": git_text(clone, "show", "-s", "--format=%B", implementation),
                "candidate_message": git_text(clone, "show", "-s", "--format=%B", sha),
                "paths_reviewed": files,
            })
            return {"spec_id": spec, "sha": sha, "status": "saved", "path": str(path),
                    "files": len(files), "bytes": path.stat().st_size}
        except (RuntimeError, ValueError, OSError, subprocess.TimeoutExpired) as error:
            return {"spec_id": spec, "sha": sha, "status": "evidence_unavailable", "error": str(error)[-600:]}

    results = []
    start = perf_counter()
    if not shortlist:
        write_json(root / "evidence_manifest.json", {
            "per_spec_cap": per_spec, "shortlist_size": 0, "seconds": 0, "cards": [],
        })
        return
    with ThreadPoolExecutor(max_workers=workers) as pool:
        pending = [pool.submit(create_card, r) for r in shortlist]
        for future in as_completed(pending):
            results.append(future.result())
            write_json(root / "evidence_manifest.json", {
                "per_spec_cap": per_spec, "shortlist_size": len(shortlist),
                "seconds": round(perf_counter() - start, 2),
                "cards": sorted(results, key=lambda r: (r["spec_id"], r["sha"])),
            })
            print(f"Evidence {len(results)}/{len(shortlist)} {results[-1]['status']}", flush=True)


def triage_queue(root, model, logged):
    manifest = read_json(root / "evidence_manifest.json")
    candidates = {(r["spec_id"], r["candidate_sha"]): r for r in read_json(root / "followup_candidates.json")}
    queue = []
    for item in manifest["cards"]:
        key = (item["spec_id"], item["sha"])
        candidate = candidates.get(key, {})
        prior = logged.get((*key, model), {})
        if item["status"] == "saved" and candidate.get("review_status") == "needs_review" and not prior.get("proposal"):
            queue.append((candidate, item))
    queue.sort(key=lambda pair: (
        pair[0]["priority"], not bool(pair[0]["changed_test_paths"]),
        len(pair[0]["all_changed_paths"]), pair[0]["candidate_landed_at"],
    ))
    return queue


def review_journal(root):
    path = root / "model_triage.json"
    rows = read_json(path) if path.exists() else []
    return {(r["spec_id"], r["candidate_sha"], r["model"]): r for r in rows}


def triage_evidence(root, limit, model, batch_keys=None):
    from rq1_clone_review import clip, infer

    output = root / "model_triage.json"
    logged = review_journal(root)
    queue = triage_queue(root, model, logged)
    if batch_keys is not None:
        selected = set(batch_keys)
        queue = [pair for pair in queue if (pair[1]["spec_id"], pair[1]["sha"]) in selected]
    for index, (candidate, item) in enumerate(queue[:limit], 1):
        card = read_json(Path(item["path"]))
        record = {"spec_id": item["spec_id"], "candidate_sha": item["sha"], "model": model,
                  "evidence_card": item["path"]}
        paths = card["paths_reviewed"]
        evidence = {
            "implementation_message": clip(card["implementation_message"], 1600),
            "candidate_message": clip(card["candidate_message"], 2200),
            "implementation_sha": candidate["implementation_sha"],
            "candidate_sha": item["sha"],
            "implementation_patch": "\n\n".join(clip(row["implementation_diff"], 1800) for row in paths),
            "candidate_patch": "\n\n".join(clip(row["candidate_diff"], 1800) for row in paths),
        }
        start = perf_counter()
        try:
            record.update(infer({"evidence": evidence}, model))
        except (OSError, ValueError, KeyError) as error:
            record["error"] = str(error)[-600:]
        record["seconds"] = round(perf_counter() - start, 2)
        logged[(item["spec_id"], item["sha"], model)] = record
        write_json(output, list(logged.values()))
        print(f"Triage {index}/{min(limit, len(queue))} {record['candidate_sha'][:8]} "
              f"{record.get('proposal', 'error')} {record['seconds']}s", flush=True)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("cache", "scan", "evidence", "triage"))
    parser.add_argument("--root", type=Path, default=Path("D:/SpecMine-RQ1"))
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--as-of", default=datetime.now(timezone.utc).isoformat())
    parser.add_argument("--evidence-per-spec", type=int, default=4)
    parser.add_argument("--review-limit", type=int, default=10)
    parser.add_argument("--model", default="gemma4:12b")
    args = parser.parse_args()
    if args.workers < 1 or args.evidence_per_spec < 1 or args.review_limit < 1:
        parser.error("Worker and evidence limits must be positive")
    root = args.root.resolve()
    setup(root)
    mappings = read_json(COHORT_RUN / "mapping_checkpoint.json")
    if args.stage == "cache":
        cache_all(root, mappings, args.workers)
    elif args.stage == "scan":
        scan_all(root, mappings, args.workers, utc(args.as_of))
    elif args.stage == "evidence":
        pack_evidence(root, args.workers, args.evidence_per_spec)
    else:
        triage_evidence(root, args.review_limit, args.model)


if __name__ == "__main__":
    main()
