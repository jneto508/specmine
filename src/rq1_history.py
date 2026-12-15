"""Retrieve per-repository union windows, complete pages and scoped evidence."""

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import timedelta
from urllib.parse import quote, urlencode
import json
import re

from rq1_github import FetchError, rest_commit, rest_event, rest_file, rest_pr, stamp, utc
from rq1_mapping import numbers_in, read_csv


def implementation_window(mapping, cutoff):
    implementations = mapping["validated_implementation"]
    if not implementations:
        return None
    start = max(utc(x["merged_at"] if x["kind"] == "pr" else x["committed_at"]) for x in implementations)
    end = start + timedelta(days=180)
    return start, end, min(end, cutoff)


def repository_bounds(mappings, cutoff):
    windows = []
    branches = set()
    for m in mappings:
        window = implementation_window(m, cutoff)
        if window and window[0] < window[2]:
            windows.append((window[0], window[2]))
            for candidate in m["validated_implementation"]:
                branch = candidate.get("landed_branch") or candidate.get("base_branch")
                if branch:
                    branches.add(branch)
            continue
        origins = [
            utc(c.get("merged_at") or c.get("committed_at")) for c in m["implementation_candidates"]
            if c["matching_spec_paths"] and c["code_paths"] and (c.get("merged_at") or c.get("committed_at"))
        ]
        if not origins:
            dates = [a["fetched_at"] for a in m["artifacts"] if a["fetched_at"]]
            for dt in dates:
                try:
                    t = utc(dt + "Z" if not dt.endswith("Z") and "+" not in dt[10:] else dt)
                    origins = [t]
                    break
                except ValueError:
                    continue
        if not origins:
            origins = [cutoff - timedelta(days=180)]
        windows.extend((t, min(t + timedelta(days=180), cutoff)) for t in origins if t < cutoff)
    return min((a for a, b in windows), default=cutoff), max((b for a, b in windows), default=cutoff), branches


def in_range(value, start, end):
    return bool(value and start < utc(value) <= end)


def merge_records(target, incoming):
    target.update({key: value for key, value in incoming.items() if value is not None and (value != "" or not target.get(key))})


def collect_repo(github, repo, mappings, output, args):
    cutoff = utc(args.as_of)
    start, end, relevant_branches = repository_bounds(mappings, cutoff)
    validated = any(m["validated_implementation"] for m in mappings)
    wider = args.file_budget
    survey_limit = max(1, min(3, args.history_pages))
    errors = []
    pulls, commits = {}, {}
    rest_pr_complete = rest_pr_attempted = False
    web_pr_complete = False
    public_pr_total = None
    branch_audit = []
    implementation_events = {}
    use_rest = validated or bool(github.token)
    release_defaults = sorted({
        b for m in mappings for entry in m["release_default_branch_values"] for b in entry["branches"]
    })

    named_default = next((m["repo_default_branch"] for m in mappings if m["repo_default_branch"]), None)
    try:
        default_probe = github.web_repo(repo)
    except FetchError as error:
        errors.append(str(error))
        default_probe = {"default_branch": None, "head": None}
    default = default_probe["default_branch"] or named_default or (release_defaults[0] if len(release_defaults) == 1 else None)
    branch_refs = sorted(relevant_branches | ({default} if default else set())) or ["HEAD"]
    for branch in branch_refs:
        probe = default_probe if branch in (default_probe["default_branch"], "HEAD") else github.web_history(repo, ref=branch, cap=1)
        head_sha = probe["head"]
        rest_attempted = rest_complete = web_complete = False
        branch_rows = {}
        if use_rest and (head_sha or branch != "HEAD"):
            rest_attempted = True
            query = urlencode({"sha": head_sha or branch, "since": stamp(start), "until": stamp(end), "per_page": 100})
            try:
                for row in github.api_pages(f"repos/{repo}/commits?{query}", rest_commit, cap=args.history_pages):
                    if in_range(row["committed_at"], start, end):
                        branch_rows[row["sha"]] = row | {"sources": ["REST branch commits"]}
                rest_complete = True
            except FetchError as error:
                errors.append(str(error))
        if not rest_complete:
            branch_data = github.web_history(
                repo, ref=head_sha or branch, lower=str((start - timedelta(days=1)).date()),
                upper=str((end + timedelta(days=1)).date()), cap=args.history_pages if validated else survey_limit,
            )
            web_complete = branch_data["complete"]
            if branch_data["error"]:
                errors.append(branch_data["error"])
            for row in branch_data["items"]:
                if in_range(row["committed_at"], start, end):
                    saved = branch_rows.setdefault(row["sha"], {"sources": []})
                    # Keep complete REST parent metadata when both list routes return the SHA.
                    for key, value in row.items():
                        if value is not None and (key not in saved or saved[key] is None):
                            saved[key] = value
                    saved["sources"].append("GitHub public branch commits")
        feed_checked = False
        if not rest_complete and not web_complete and branch != "HEAD":
            try:
                feed = github.branch_atom(repo, branch)
                feed_checked = True
                for row in feed:
                    if in_range(row["committed_at"], start, end) and row["sha"] not in branch_rows:
                        branch_rows[row["sha"]] = row | {"sources": ["GitHub recent branch Atom feed"]}
            except FetchError as error:
                errors.append(str(error))
        for sha, row in branch_rows.items():
            saved = commits.setdefault(sha, {"branches": [], "sources": []})
            saved["branches"].append(branch)
            saved["sources"] = sorted(set(saved["sources"] + row.pop("sources")))
            merge_records(saved, row)
        branch_audit.append({
            "branch": branch, "head_sha": head_sha, "rest_attempted": rest_attempted,
            "rest_complete": rest_complete, "public_pagination_complete": web_complete,
            "recent_atom_feed_checked": feed_checked,
            "commits": len(branch_rows), "parent_lists": sum(r.get("parents") is not None for r in branch_rows.values()),
        })

    if use_rest:
        rest_pr_attempted = True
        try:
            for row in github.api_pages(
                f"repos/{repo}/pulls?state=closed&sort=created&direction=desc&per_page=100",
                rest_pr, cap=args.history_pages,
            ):
                if in_range(row["merged_at"], start, end):
                    pulls[row["number"]] = row | {"sources": ["REST closed PR list"]}
            rest_pr_complete = True
        except FetchError as error:
            errors.append(str(error))
    if not rest_pr_complete:
        public = github.web_prs(repo, start, end, args.history_pages if validated else survey_limit)
        web_pr_complete = public["complete"]
        public_pr_total = public["total"]
        if public["error"]:
            errors.append(public["error"])
        for row in public["items"]:
            if in_range(row["merged_at"], start, end):
                saved = pulls.setdefault(row["number"], {"sources": []})
                merge_records(saved, row)
                saved["sources"].append("GitHub paginated repository PR page")

    if validated:
        for m in mappings:
            for implementation in m["validated_implementation"]:
                if not implementation.get("number"):
                    continue
                n = implementation["number"]
                if n in implementation_events:
                    continue
                implementation_events[n] = []
                try:
                    implementation_events[n].extend(
                        e for e in github.api_pages(f"repos/{repo}/issues/{n}/timeline?per_page=100", rest_event, cap=5)
                        if e["event"] in {"referenced", "cross-referenced", "reverted", "closed", "connected"}
                    )
                except FetchError as error:
                    errors.append(str(error))
    package_terms = {
        p for m in mappings for p in (
            m["change_dir"].rsplit("/", 1)[-1],
            re.sub(r"^\d{4}-\d{2}-\d{2}-", "", m["change_dir"].rsplit("/", 1)[-1]),
        )
    }
    implementation_numbers = {
        c["number"] for m in mappings for c in m["validated_implementation"] if c.get("number")
    }
    topical_tokens = {
        word for term in package_terms for word in re.findall(r"[a-z]{4,}", term.lower())
        if word not in {"with", "from", "archive", "change", "implementation", "feature"}
    }
    pr_order = sorted(pulls, key=lambda n: (
        not (implementation_numbers & set(numbers_in(repo, pulls[n].get("title")))),
        not any(term.replace("-", " ") in (pulls[n].get("title") or "").lower() for term in package_terms),
        -len(topical_tokens & set(re.findall(r"[a-z]{4,}", (pulls[n].get("title") or "").lower()))),
        n,
    ))
    budget = wider if validated else 0
    evidence_budget = budget
    for number in pr_order[:budget]:
        p = pulls[number]
        if not p.get("merge_sha"):
            try:
                pr_detail = github.web_pr(repo, number)
                if pr_detail["state"] != "merged" or pr_detail["merged_at"] != p["merged_at"]:
                    raise FetchError("PR detail disagreed with enumerated merge status or timestamp")
                merge_records(p, pr_detail)
            except FetchError as error:
                errors.append(str(error))
        try:
            associated = []
            if github.token:
                try:
                    associated = list(github.api_pages(f"repos/{repo}/pulls/{number}/commits?per_page=100", rest_commit))
                except FetchError as error:
                    errors.append(str(error))
            if not associated:
                associated = github.pr_patch_commits(repo, number)
            p["associated_commits"] = associated
        except FetchError as error:
            errors.append(str(error))
        try:
            files = None
            if github.token:
                try:
                    received = list(github.api_pages(f"repos/{repo}/pulls/{number}/files?per_page=100", rest_file))
                    if len(received) < 3000:
                        files = received
                        p["files_complete"] = True
                        p["file_source"] = "REST paginated PR files"
                except FetchError as error:
                    errors.append(str(error))
            if files is None:
                files = github.diff(repo, f"pull/{number}")
                p["file_source"] = "GitHub public PR diff"
                p["files_complete"] = None  # The raw diff endpoint does not establish GitHub's reported file count.
            p["files"] = files
        except FetchError as error:
            errors.append(str(error))

    pr_by_sha = defaultdict(set)
    for p in pulls.values():
        if p.get("merge_sha"):
            pr_by_sha[p["merge_sha"]].add(p["number"])
        for c in p.get("associated_commits", []):
            pr_by_sha[c["sha"]].add(p["number"])
    scope_paths = {
        p for m in mappings if m["validated_implementation"] for p in m["resolved_code_paths"]
    }
    # Path-history evidence independently finds possible direct integrations.
    for path in sorted(scope_paths)[:min(12, evidence_budget)]:
        for branch in sorted(relevant_branches or ({default} if default else {"HEAD"})):
            data = github.web_history(
                repo, ref=branch, path=path, lower=str(start.date()), upper=str((end + timedelta(days=1)).date()), cap=2,
            )
            if data["error"]:
                errors.append(data["error"])
            for row in data["items"]:
                sha = row["sha"]
                if not in_range(row["committed_at"], start, end):
                    continue
                saved = commits.setdefault(sha, row | {"branches": [branch], "sources": ["GitHub path history"]})
                saved.setdefault("path_hits", [])
                if path not in saved["path_hits"]:
                    saved["path_hits"].append(path)
    selected_commits = sorted(commits, key=lambda sha: (
        not bool(commits[sha].get("path_hits")),
        not bool(implementation_numbers & set(numbers_in(repo, commits[sha].get("message")))),
        not bool(re.search(r"\b(fix|bug|regression|repair|revert)\b", commits[sha].get("message") or "", re.I)),
        commits[sha]["committed_at"],
    ))
    checked = 0
    for sha in selected_commits:
        c = commits[sha]
        c["associated_pr_numbers"] = sorted(pr_by_sha[sha])
        c["association_status"] = "matched_merge_or_PR_member_SHA" if pr_by_sha[sha] else "unresolved"
        if pr_by_sha[sha] or checked >= budget:
            continue
        if not (c.get("path_hits") or implementation_numbers & set(numbers_in(repo, c.get("message")))
                or re.search(r"\b(fix|bug|regression|repair|revert)\b", c.get("message") or "", re.I)):
            continue
        checked += 1
        if c.get("parents") is None:
            try:
                merge_records(c, github.web_commit(repo, sha))
            except FetchError as error:
                errors.append(str(error))
        if github.token or checked <= 2:
            try:
                assoc = list(github.api_pages(f"repos/{repo}/commits/{sha}/pulls?per_page=100", rest_pr, cap=5))
                c["associated_pr_numbers"] = sorted({p["number"] for p in assoc if p["merged_at"]})
                c["association_status"] = (
                    "verified_PR_association" if c["associated_pr_numbers"] else "GitHub_returned_no_merged_PR_association"
                )
            except FetchError as error:
                errors.append(str(error))
        try:
            c["files"] = github.diff(repo, f"commit/{sha}")
        except FetchError as error:
            errors.append(str(error))

    result = {
        "repo_name": repo, "query_start": stamp(start), "query_end": stamp(end), "validated_focus": validated,
        "default_branch": default, "release_default_branches": release_defaults,
        "rest_pr_attempted": rest_pr_attempted, "rest_pr_complete": rest_pr_complete,
        "public_pr_pagination_complete": web_pr_complete, "public_pr_reported_total": public_pr_total,
        "branch_coverage": branch_audit, "implementation_events": implementation_events,
        "pulls": list(pulls.values()), "commits": list(commits.values()),
        "errors": sorted(set(errors)), "file_budget": budget,
    }
    checkpoint = output / "history_checkpoints" / f"{repo.replace('/', '__')}.json"
    if checkpoint.exists():
        previous = json.loads(checkpoint.read_text(encoding="utf-8"))
        if (previous["query_start"], previous["query_end"]) == (result["query_start"], result["query_end"]):
            for field, identity in (("pulls", "number"), ("commits", "sha")):
                merged = {row[identity]: row for row in previous[field]}
                for row in result[field]:
                    saved = merged.setdefault(row[identity], {})
                    for key in ("associated_commits", "associated_pr_numbers", "path_hits", "branches", "sources"):
                        if not row.get(key) and saved.get(key):
                            row.pop(key, None)
                    if row.get("association_status") == "unresolved" and saved.get("association_status") not in (None, "unresolved"):
                        row.pop("association_status")
                    merge_records(saved, row)
                result[field] = list(merged.values())
            result["rest_pr_complete"] |= previous["rest_pr_complete"]
            result["public_pr_pagination_complete"] |= previous["public_pr_pagination_complete"]
            prior_branches = {b["branch"]: b for b in previous["branch_coverage"]}
            for index, entry in enumerate(result["branch_coverage"]):
                old = prior_branches.get(entry["branch"])
                if old and old["rest_complete"] and old["head_sha"] == entry["head_sha"] and not entry["rest_complete"]:
                    result["branch_coverage"][index] = old
            result["errors"] = sorted(set(result["errors"] + previous["errors"]))
    temp = checkpoint.with_suffix(".tmp")
    temp.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    temp.replace(checkpoint)
    return result


def collect_all(github, mappings, output, args):
    by_repo = defaultdict(list)
    for m in mappings:
        by_repo[m["repo_name"]].append(m)
    (output / "history_checkpoints").mkdir(exist_ok=True)
    ordered = sorted(by_repo, key=lambda repo: (
        not any(m["validated_implementation"] for m in by_repo[repo]), repo.casefold(),
    ))
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        tasks = {pool.submit(collect_repo, github, repo, by_repo[repo], output, args): repo for repo in ordered}
        for index, future in enumerate(as_completed(tasks), 1):
            result = future.result()
            print(f"History {index}/{len(ordered)} {result['repo_name']}: {len(result['pulls'])} PRs, "
                  f"{len(result['commits'])} commits", flush=True)


def collect_targeted(github, mappings, output):
    """Hydrate selected in-scope candidates without rerunning repository sweeps."""
    repos = {m["repo_name"] for m in mappings if m["validated_implementation"]}
    for request in read_csv(output / "evidence_queue.csv"):
        repo = request["repo_name"]
        if repo not in repos:
            raise ValueError(f"Evidence request outside validated scored cohort: {repo}")
        path = output / "history_checkpoints" / f"{repo.replace('/', '__')}.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        number = int(request["pr_number"])
        candidate = next((p for p in data["pulls"] if p["number"] == number), None)
        if candidate is None:
            raise ValueError(f"Evidence request outside repository window inventory: {repo}#{number}")
        actions = (
            ("identity", lambda: merge_records(candidate, github.web_pr(repo, number))),
            ("files", lambda: candidate.update(files=github.diff(repo, f"pull/{number}"),
                                              file_source="GitHub public PR diff")),
            ("member_commits", lambda: candidate.update(associated_commits=github.pr_patch_commits(repo, number))),
        )
        for source, action in actions:
            try:
                action()
            except FetchError as error:
                data["errors"].append(f"{repo}#{number} {source}: {error}")
        candidate["linked_issues"] = []
        for issue in json.loads(request.get("issue_numbers") or "[]"):
            try:
                candidate["linked_issues"].append(github.web_issue(repo, issue))
            except FetchError as error:
                data["errors"].append(f"{repo}#{number} linked issue {issue}: {error}")
        data["errors"] = sorted(set(data["errors"]))
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        temp.replace(path)
