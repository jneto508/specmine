"""Generate scoped outcomes, evidence inventories and a coverage-aware chart."""

from collections import Counter, defaultdict
from datetime import timedelta
import json
import re

import duckdb

from followup_fix_detection import SCORE_COLUMNS, write_csv, write_json
from rq1_github import stamp, utc
from rq1_history import implementation_window, in_range
from rq1_mapping import numbers_in, read_csv, rows


CANDIDATE_FIELDS = (
    "focal_change_id", "tool", "repo_name", "candidate_key", "candidate_kind", "pr_number",
    "github_pr_id", "integration_sha", "base_branch", "timestamp", "title_or_message", "url",
    "changed_paths", "overlapping_paths", "explicit_references", "issue_references",
    "signals", "patch_available", "regression_test_paths", "pr_association_status",
    "classification", "evidence", "evidence_urls", "verification_method", "justification", "remaining_uncertainty",
)
CORRECTIVE = re.compile(r"\b(fix(?:es|ed)?|bugs?|regression|correct(?:s|ed)?|repair(?:s|ed)?|revert(?:s|ed)?)\b", re.I)
STOP = {"fix", "add", "change", "support", "update", "setup", "from", "with", "and", "feature"}


def local_prs(root, repos):
    base = (root / "data").as_posix().replace("'", "''")
    with duckdb.connect() as db:
        db.execute("CREATE TEMP TABLE targets AS SELECT unnest(?::VARCHAR[]) AS repo_name", [repos])
        return rows(db, f"""
            SELECT p.tool, p.repo_name, p.pr_number AS number, p.id AS release_row_id, p.title,
                   p.merged_at, p.base_branch,
                   coalesce(list(DISTINCT f.file_path ORDER BY f.file_path)
                     FILTER (WHERE f.file_path IS NOT NULL), []) AS local_paths
            FROM read_parquet('{base}/pull_requests.parquet') p JOIN targets t USING (repo_name)
            LEFT JOIN read_parquet('{base}/pr_files.parquet') f USING (tool, repo_name, pr_number)
            WHERE p.is_merged=1 AND try_cast(p.merged_at AS TIMESTAMPTZ) IS NOT NULL
            GROUP BY ALL
        """)


def canonical(kind, item):
    return f"pr:{item['number']}" if kind == "pr" else f"commit:{item['sha']}"


def scope_for(mapping):
    tracked = set(mapping["resolved_code_paths"])
    for implementation in mapping["validated_implementation"]:
        manual = implementation.get("review_scope_paths")
        if manual:
            tracked.update(manual)
        elif len(implementation.get("changed_spec_packages", [])) > 1 and implementation["matching_task_paths"]:
            tracked.update(implementation["matching_task_paths"])
        else:
            tracked.update(implementation["code_paths"])
    return tracked


def pilot_evidence(root, mappings, cutoff, out):
    known = {m["spec_id"]: m for m in mappings}
    archived = read_csv(root / "research/rq1_followup_verification/candidate_verification.csv")
    decisions, audit = {}, []
    for row in archived:
        if row["classification"] != "confirmed":
            continue
        spec_id = row["spec_id"]
        m = known.get(spec_id)
        anchor_matches = m and any(
            str(p.get("number")) == row["implementation_pr_number"]
            and p.get("merge_sha") == row["implementation_merge_sha"] for p in m["validated_implementation"]
        )
        window = implementation_window(m, cutoff) if anchor_matches else None
        same_window = bool(window and in_range(row["integration_at"], window[0], window[2]))
        candidate = f"pr:{row['verified_pr_number']}" if row["verified_pr_number"] else f"commit:{row['integration_sha']}"
        audit.append({
            "spec_id": spec_id, "repo_name": row["repo_name"], "candidate_key": candidate,
            "implementation_pr_number": row["implementation_pr_number"], "integration_sha": row["integration_sha"],
            "in_scored_cohort": bool(m), "validated_anchor_matches": bool(anchor_matches),
            "in_observation_window": same_window, "included": same_window,
            "reason": "Same scored spec and validated implementation" if same_window else (
                "Exact spec ID absent from scored cohort" if not m else
                "Implementation identity or observation window did not match"
            ),
            "evidence_url": row["candidate_url"], "prior_evidence": row["justification"],
        })
        if same_window:
            decisions[(spec_id, candidate)] = row
    write_csv(out / "pilot_fix_reconciliation.csv", audit)
    return decisions


def candidates_for(mapping, data, local, decisions, prior, cutoff):
    window = implementation_window(mapping, cutoff)
    if not window or window[0] >= window[2]:
        return []
    start, _, observed = window
    spec_id, repo = mapping["spec_id"], mapping["repo_name"]
    tracked = scope_for(mapping)
    implementations = mapping["validated_implementation"]
    target_branches = {p.get("landed_branch") or p.get("base_branch") for p in implementations}
    original_prs = {p["number"] for p in implementations if p.get("number")}
    anchor_shas = {p.get("merge_sha") or p.get("sha") for p in implementations}
    anchor_shas.discard(None)
    baseline_issues = set()
    timelines = data.get("implementation_events", {})
    linked_numbers = set()
    timeline_shas = set()
    for p in implementations:
        baseline_issues.update(int(n) for n in re.findall(
            r"\b(?:close[sd]?|fix(?:es|ed)?|resolve[sd]?)\s+#(\d+)", p.get("body") or "", re.I,
        ))
        for event in timelines.get(str(p.get("number")), []):
            url = event.get("source_url") or ""
            match = re.fullmatch(rf"https://github\.com/{re.escape(repo)}/(pull|issues)/(\d+)", url, re.I)
            if match and match[1].lower() == "pull":
                linked_numbers.add(int(match[2]))
            if match and match[1].lower() == "issues":
                baseline_issues.add(int(match[2]))
            if event.get("commit_sha"):
                timeline_shas.add(event["commit_sha"])
    linked_numbers.update(
        n for link in mapping["explicit_links"] if link["rel"] == "pr"
        for n in numbers_in(repo, link["target"])
    )
    slug = re.sub(r"^\d{4}-\d{2}-\d{2}-", "", mapping["change_dir"].rsplit("/", 1)[-1]).lower()
    significant = {t for t in re.findall(r"[a-zA-Z]{4,}", slug) if t not in STOP}
    pulls = {p["number"]: p.copy() for p in data.get("pulls", [])}
    for item in local:
        saved = pulls.setdefault(item["number"], item | {"sources": ["SpecMine release"]})
        saved["local_paths"] = sorted(set(saved.get("local_paths", ())) | set(item["local_paths"]))
    # With no validated association, a standalone-looking commit remains a candidate only.
    inventory = [("pr", p) for p in pulls.values()]
    inventory.extend(("commit", c) for c in data.get("commits", []) if not c.get("associated_pr_numbers"))
    candidates = {}
    for kind, item in inventory:
        candidate_key = canonical(kind, item)
        timestamp = item.get("merged_at") if kind == "pr" else item.get("committed_at")
        if not in_range(timestamp, start, observed):
            continue
        sha = item.get("merge_sha") or item.get("sha")
        if sha in anchor_shas or (kind == "pr" and item["number"] in original_prs):
            continue
        files = item.get("files", [])
        paths = {p for f in files for p in (f["path"], f.get("previous_path")) if p}
        paths.update(item.get("local_paths") or ())
        paths.update(item.get("path_hits") or ())
        overlapping = paths & tracked
        associated_text = "\n".join(str(c.get("message") or "") for c in item.get("associated_commits", []))
        title = item.get("title") or item.get("message") or ""
        prose = "\n".join((title, item.get("body") or "", associated_text))
        numbers = set(numbers_in(repo, prose))
        mentioned_anchors = sorted(original_prs & numbers)
        mentioned_shas = sorted(s for s in anchor_shas if re.search(rf"\b{s[:12]}[0-9a-f]*\b", prose, re.I))
        issue_hits = numbers & baseline_issues
        timeline_hit = (kind == "pr" and item["number"] in linked_numbers) or sha in timeline_shas
        terms_in_title = set(re.findall(r"[a-z]{4,}", title.split("\n", 1)[0].lower()))
        textual = bool(CORRECTIVE.search(prose) and (
            (slug and slug in prose.lower()) or len(significant & terms_in_title) >= 2
        ))
        signals = [
            label for active, label in (
                (overlapping, "code_path_overlap"), (mentioned_anchors, "implementation_PR_number_mention"),
                (mentioned_shas, "implementation_SHA_mention"), (issue_hits, "shared_issue_number"),
                (timeline_hit, "timeline_or_spec_reference"), (textual, "scoped_corrective_language"),
            ) if active
        ]
        decision = decisions.get((spec_id, candidate_key))
        if not (signals or decision):
            continue
        tests = sorted(p for p in paths if re.search(r"(^|/)(tests?|__tests__|specs?)/|[._-](test|spec)\.", p, re.I)
                       and not p.startswith("openspec/"))
        record = {
            "focal_change_id": spec_id, "tool": "openspec", "repo_name": repo, "candidate_key": candidate_key,
            "candidate_kind": kind, "pr_number": item.get("number"), "github_pr_id": item.get("github_pr_id"),
            "integration_sha": sha, "base_branch": item.get("base_branch") or "|".join(item.get("branches", [])),
            "timestamp": timestamp, "title_or_message": title, "url": item.get("url") or
            f"https://github.com/{repo}/" + (f"pull/{item['number']}" if kind == "pr" else f"commit/{sha}"),
            "changed_paths": sorted(paths), "overlapping_paths": sorted(overlapping),
            "explicit_references": {"implementation_PR_numbers": mentioned_anchors, "implementation_SHAs": mentioned_shas,
                                    "timeline_match": bool(timeline_hit)},
            "issue_references": {
                "shared_implementation_issue_numbers": sorted(issue_hits),
                "retrieved_candidate_issues": [
                    {"number": issue["number"], "url": issue["url"], "title": issue["title"]}
                    for issue in item.get("linked_issues", [])
                ],
            }, "signals": signals,
            "patch_available": any(f.get("patch") for f in files), "regression_test_paths": tests,
            "pr_association_status": item.get("association_status") if kind == "commit" else "repository_PR",
            "classification": decision["classification"] if decision else "ambiguous",
            "evidence": decision["evidence"] if decision else ", ".join(signals),
            "evidence_urls": [decision["evidence_url"]] if decision and decision.get("evidence_url") else [],
            "verification_method": decision["verification_method"] if decision else "structured retrieval and scoped reference screen",
            "justification": decision["justification"] if decision else "The retrieval signals do not establish defect origin or correction.",
            "remaining_uncertainty": decision.get("remaining_uncertainty", "") if decision else (
                "The commit may belong to a PR and the landed corrective behavior is unverified." if kind == "commit"
                and item.get("association_status") != "GitHub_returned_no_merged_PR_association"
                else "Needs behavior-level or regression evidence linking the fix to this implementation."
            ),
        }
        if decision and decision["classification"] == "confirmed":
            landed_branches = {record["base_branch"]} if kind == "pr" else set(item.get("branches", []))
            if not target_branches & landed_branches:
                raise ValueError(f"Confirmed fix requires target-branch integration evidence: {candidate_key}")
            if kind == "commit" and record["pr_association_status"] != "GitHub_returned_no_merged_PR_association":
                raise ValueError(f"Confirmed direct fix requires verified standalone association status: {candidate_key}")
            if kind == "commit" and not item.get("parents"):
                raise ValueError(f"Confirmed direct fix requires verified parent SHA evidence: {candidate_key}")
            if kind == "pr" and not (record["github_pr_id"] and record["integration_sha"]):
                raise ValueError(f"Confirmed PR requires verified upstream identity: {candidate_key}")
        candidates[candidate_key] = record
    for (focal, candidate_key), item in prior.items():
        if focal != spec_id:
            continue
        previous = candidates.get(candidate_key, dict.fromkeys(CANDIDATE_FIELDS))
        previous.update(
            focal_change_id=focal, tool="openspec", repo_name=repo, candidate_key=candidate_key,
            candidate_kind="pr" if item.get("verified_pr_number") else "commit", pr_number=item.get("verified_pr_number"),
            github_pr_id=item.get("verified_github_pr_id"), integration_sha=item["integration_sha"],
            timestamp=item["integration_at"], url=item["candidate_url"], classification="confirmed",
            evidence=item["justification"], evidence_urls=[v for v in (item["candidate_url"], item.get("supporting_url")) if v],
            verification_method=item["verification_method"],
            justification=item["justification"], remaining_uncertainty=item.get("pr_mapping_status"),
        )
        candidates[candidate_key] = previous
    return sorted(candidates.values(), key=lambda x: (x["timestamp"], x["candidate_key"]))


def inventory_tables(history, output):
    prs, commits, audit = [], [], []
    for repo, d in sorted(history.items()):
        for p in d["pulls"]:
            prs.append({"repo_name": repo} | {
                key: p.get(key) for key in (
                    "number", "github_pr_id", "title", "body", "state", "created_at", "merged_at", "base_branch",
                    "head_branch", "merge_sha", "head_sha", "sources", "associated_commits", "file_source", "files_complete",
                    "linked_issues",
                )
            } | {"changed_paths": [f["path"] for f in p.get("files", [])], "url": p.get("url")})
        for c in d["commits"]:
            commits.append({"repo_name": repo} | {
                key: c.get(key) for key in (
                    "sha", "message", "authored_at", "committed_at", "timestamp_source", "parents", "branches", "sources", "path_hits",
                    "associated_pr_numbers", "association_status", "url",
                )
            } | {"changed_paths": [f["path"] for f in c.get("files", [])]})
        audit.append({
            "repo_name": repo, "query_start": d["query_start"], "query_end": d["query_end"],
            "validated_focus": d["validated_focus"], "default_branch": d["default_branch"],
            "release_default_branches": d["release_default_branches"], "rest_pr_attempted": d["rest_pr_attempted"],
            "rest_pr_pagination_complete": d["rest_pr_complete"], "public_pr_pagination_complete": d["public_pr_pagination_complete"],
            "public_pr_reported_total": d["public_pr_reported_total"], "merged_prs_retrieved": len(d["pulls"]),
            "prs_with_retrieved_paths": sum(bool(p.get("files")) for p in d["pulls"]),
            "prs_with_verified_complete_files": sum(p.get("files_complete") is True for p in d["pulls"]),
            "commit_count": len(d["commits"]),
            "verified_standalone_association": sum(c.get("association_status") == "GitHub_returned_no_merged_PR_association" for c in d["commits"]),
            "reconciled_pr_associations": sum(bool(c.get("associated_pr_numbers")) for c in d["commits"]),
            "unresolved_pr_associations": sum(c.get("association_status") == "unresolved" for c in d["commits"]),
            "branch_coverage": d["branch_coverage"], "api_or_public_errors": d["errors"],
        })
    write_csv(output / "repository_pr_inventory.csv", prs, None if prs else ("repo_name", "number", "merged_at"))
    write_csv(output / "repository_commit_inventory.csv", commits, None if commits else ("repo_name", "sha", "committed_at"))
    write_csv(output / "repository_coverage_audit.csv", audit)
    return prs, commits, audit


def build_outputs(cohort, mappings, output, as_of, root):
    cutoff = utc(as_of)
    history = {}
    for file in sorted((output / "history_checkpoints").glob("*.json")):
        d = json.loads(file.read_text(encoding="utf-8"))
        history[d["repo_name"]] = d
    repos = sorted({s["repo_name"] for s in cohort})
    missing = set(repos) - history.keys()
    for repo in missing:
        history[repo] = {
            "repo_name": repo, "query_start": None, "query_end": None, "validated_focus": False, "default_branch": None,
            "release_default_branches": [], "rest_pr_attempted": False, "rest_pr_complete": False,
            "public_pr_pagination_complete": False, "public_pr_reported_total": None, "branch_coverage": [],
            "pulls": [], "commits": [], "errors": ["No history checkpoint available"],
        }
    prior = pilot_evidence(root, mappings, cutoff, output)
    decisions = {(x["focal_change_id"], x["candidate_key"]): x for x in read_csv(output / "followup_adjudications.csv")}
    if any(x["classification"] not in {"confirmed", "unrelated", "ambiguous"}
           or not (x["justification"] and x["evidence"] and x["verification_method"]) for x in decisions.values()):
        raise ValueError("Every review requires a supported classification and justification")
    by_repo = defaultdict(list)
    for item in local_prs(root, repos):
        by_repo[item["repo_name"]].append(item)
    candidates = []
    coverage_reviews = {
        c["spec_id"]: c["evidence"] for c in read_csv(output / "coverage_adjudications.csv")
        if c.get("evidence", "").strip()
    }
    result, coverage = [], []
    for s, mapping in zip(cohort, mappings, strict=True):
        if s["spec_id"] != mapping["spec_id"]:
            raise ValueError("Mapping checkpoint does not match scoring order")
        spec_id, repo = s["spec_id"], s["repo_name"]
        h = history[repo]
        reviewed = candidates_for(mapping, h, by_repo[repo], decisions, prior, cutoff)
        candidates.extend(reviewed)
        counts = Counter(x["classification"] for x in reviewed)
        window = implementation_window(mapping, cutoff)
        elapsed = bool(window and window[1] <= cutoff)
        branches = {p.get("landed_branch") or p.get("base_branch") for p in mapping["validated_implementation"]}
        parent_coverage = {b["branch"] for b in h["branch_coverage"] if b["rest_complete"]}
        history_start, history_end = utc(h["query_start"]), utc(h["query_end"])
        time_covered = bool(window and history_start and history_end and history_start <= window[0] and history_end >= window[2])
        relevant = [p for p in h["pulls"] if window and in_range(p["merged_at"], window[0], window[2])]
        files_complete = bool(window and h["rest_pr_complete"] and all(p.get("files_complete") for p in relevant))
        human_review_complete = bool(
            window and spec_id in coverage_reviews and not counts["ambiguous"]
            and all(x["verification_method"] != "structured retrieval and scoped reference screen" for x in reviewed)
        )
        unresolved_commit_membership = sum(
            c.get("association_status") in (None, "unresolved")
            for c in h["commits"] if window and in_range(c["committed_at"], window[0], window[2])
        )
        full = bool(elapsed and time_covered and h["rest_pr_complete"] and branches and branches <= parent_coverage
                    and files_complete and human_review_complete and not unresolved_commit_membership)
        state = "unanchored" if not window else ("complete" if full else ("immature" if not elapsed else "partial_history_or_review"))
        cov = {
            "spec_id": spec_id, "repo_name": repo, "mapping_status": mapping["status"],
            "elapsed_180d": elapsed if window else None, "window_is_in_history_query": time_covered,
            "rest_pr_history_complete": h["rest_pr_complete"], "public_pr_history_complete": h["public_pr_pagination_complete"],
            "implementation_branches_with_rest_history": sorted(parent_coverage & branches),
            "implementation_branch_commit_history_complete": bool(branches and branches <= parent_coverage),
            "pr_file_history_complete": files_complete, "resolved_task_paths": len(mapping["resolved_code_paths"]),
            "unresolved_task_refs": sum(not c["exists_at_anchor"] or not c["resolved_path"] for c in mapping["code_refs"]),
            "unresolved_commit_membership": unresolved_commit_membership if window else None,
            "candidate_review_complete": human_review_complete, "coverage_review_evidence": coverage_reviews.get(spec_id),
            "coverage_status": state,
        }
        coverage.append(cov)
        result.append({
            "spec_id": spec_id, "repo_name": repo, "change_dir": s["change_dir"],
            **{c: s.get(c) for c in SCORE_COLUMNS}, "mapping_status": mapping["status"],
            "implementation_pr_numbers": [p["number"] for p in mapping["validated_implementation"] if p["kind"] == "pr"],
            "implementation_shas": [p.get("merge_sha") or p.get("sha") for p in mapping["validated_implementation"]],
            "implementation_timestamp": stamp(window[0]) if window else None,
            "observation_window_end": stamp(window[1]) if window else None,
            "observed_through": stamp(window[2]) if window else None, "elapsed_180d": cov["elapsed_180d"],
            "confirmed_fix_count_to_date": counts["confirmed"] if counts["confirmed"] or full else None,
            "confirmed_fix_count_180d": counts["confirmed"] if full else None,
            "total_candidates_examined": len(reviewed) if window else None,
            "confirmed_candidate_count": counts["confirmed"] if reviewed else None,
            "unrelated_candidate_count": counts["unrelated"] if reviewed else None,
            "ambiguous_candidate_count": counts["ambiguous"] if reviewed else None,
            "coverage_status": state, "notes": mapping["evidence_note"],
        })
    pr_rows, commit_rows, repo_audit = inventory_tables(history, output)
    applied = {(c["focal_change_id"], c["candidate_key"]) for c in candidates}
    if set(decisions) - applied:
        raise ValueError(f"Adjudications missing from the in-window inventory: {sorted(set(decisions) - applied)}")
    write_csv(output / "candidate_changes.csv", candidates, CANDIDATE_FIELDS)
    for label, file in (("confirmed", "verified_followup_fixes.csv"), ("ambiguous", "ambiguous_candidates.csv")):
        write_csv(output / file, [c for c in candidates if c["classification"] == label], CANDIDATE_FIELDS)
    write_csv(output / "followup_fix_results.csv", result)
    write_csv(output / "focal_change_coverage.csv", coverage)
    metrics = {
        "scored_specifications": len(cohort), "repositories": len(repos),
        "mapping": dict(Counter(m["status"] for m in mappings)),
        "artifact_hashes_match": sum(m["all_artifact_hashes_match"] for m in mappings),
        "repositories_with_history_attempt": len(history) - len(missing),
        "inventory_prs": len(pr_rows), "inventory_commits": len(commit_rows),
        "rest_pr_complete_repos": sum(a["rest_pr_pagination_complete"] for a in repo_audit),
        "public_pr_complete_repos": sum(a["public_pr_pagination_complete"] for a in repo_audit),
        "repos_with_rest_commit_history": sum(any(b["rest_complete"] for b in a["branch_coverage"]) for a in repo_audit),
        "pr_rows_with_retrieved_paths": sum(a["prs_with_retrieved_paths"] for a in repo_audit),
        "pr_rows_with_verified_complete_files": sum(a["prs_with_verified_complete_files"] for a in repo_audit),
        "verified_full_window_counts": sum(r["confirmed_fix_count_180d"] is not None for r in result),
        "candidate_classifications": dict(Counter(c["classification"] for c in candidates)),
        "included_prior_fixes": len(prior),
        "anchored_windows_elapsed": sum(r["elapsed_180d"] is True for r in result),
        "anchored_windows_immature": sum(r["elapsed_180d"] is False for r in result),
    }
    write_json(output / "run_metrics.json", metrics)
    write_report(result, candidates, metrics, as_of, output)
    chart(result, output)
    print(json.dumps(metrics, ensure_ascii=False), flush=True)


def write_report(result, candidates, metrics, as_of, output):
    m, c = metrics, metrics["candidate_classifications"]
    report = [
        "# SpecMine RQ1 follow-up fix detection", "",
        f"The run processed **{m['scored_specifications']} scored specifications across {m['repositories']} "
        f"repositories** at the frozen UTC cutoff \`{as_of}\`. All {m['artifact_hashes_match']} scored bundles matched "
        "their released artifact hashes. The repository survey includes provisional retrieval ranges for unanchored cases. "
        "Only validated implementations enter outcome screening.", "",
        "| Measure | Count |", "| --- | ---: |",
        f"| Validated implementation mappings | {m['mapping'].get('validated', 0)} |",
        f"| Ambiguous implementation mappings | {m['mapping'].get('ambiguous', 0)} |",
        f"| Unmatched implementation mappings | {m['mapping'].get('unmatched', 0)} |",
        f"| Repositories with a history attempt | {m['repositories_with_history_attempt']} |",
        f"| Merged PRs retrieved across the repository survey | {m['inventory_prs']} |",
        f"| Commit records retrieved across the repository survey | {m['inventory_commits']} |",
        f"| PRs with retrieved changed paths | {m['pr_rows_with_retrieved_paths']} |",
        f"| Screened candidates | {sum(c.values())} |",
        f"| Confirmed corrective changes in the screened pool | {c.get('confirmed', 0)} |",
        f"| Unrelated candidates | {c.get('unrelated', 0)} |",
        f"| Ambiguous candidates | {c.get('ambiguous', 0)} |",
        f"| Reportable full-window counts | {m['verified_full_window_counts']} |", "",
        "## Method", "",
        "DuckDB joined the scored paths and content hashes to released artifacts, then linked task paths and release PR rows "
        "using exact repository and file paths. The PR-to-file join used the tool, repository and PR number together. "
        "The traceability profile records which types and provenances occur in the full release. GitHub tasks-file history and "
        "implementation patches supplied upstream evidence. Reviews distinguish code integration, planning edits and archival moves.", "",
        "Each eligible window begins at the final verified integration in its implementation episode. The scope is strictly after "
        "that timestamp through day 180, with an inclusive cutoff for observations to date. PR enumeration and branch histories "
        "run over the union of repository ranges. The screen combines scoped file overlap, same-repository references, "
        "issue and timeline metadata and corrective language. Positive calls require evidence of the introduced defect and "
        "its correction. Evidence is reviewed statically. Commit membership is matched by verified merge and PR-member identities, "
        "and an unknown association remains explicit.", "",
        "## Confirmed examples", "",
    ]
    confirmed = [r for r in candidates if r["classification"] == "confirmed"]
    if not confirmed:
        report.extend(["The screened pool has no verified corrective change to report yet.", ""])
    for r in confirmed:
        report.extend([
            f"- **{r['repo_name']} {r['candidate_key']}**. {r['evidence']} "
            f"{r['justification']} [Corrective change]({r['url']})",
        ])
    report.extend([
        "", "## Counts by validated specification", "",
        "An em dash represents a withheld count. The results CSV includes all scored specs, including unanchored cases.", "",
        "| Specification | Implementation | Day 180 | Verified to date | Full 180 days | Coverage |",
        "| --- | --- | --- | ---: | ---: | --- |",
    ])
    for row in result:
        if row["mapping_status"] != "validated":
            continue
        implementation = ", ".join(f"#{n}" for n in row["implementation_pr_numbers"]) or ", ".join(s[:12] for s in row["implementation_shas"])
        known = row["confirmed_fix_count_to_date"]
        full = row["confirmed_fix_count_180d"]
        report.append(
            f"| {row['repo_name']} / {row['change_dir'].rsplit('/', 1)[-1]} | {implementation} | "
            f"{row['observation_window_end'][:10]} | {known if known is not None else '—'} | "
            f"{full if full is not None else '—'} | {row['coverage_status'].replace('_', ' ')} |"
        )
    report.extend([
        "", "## Coverage and remaining work", "",
        f"{m['anchored_windows_elapsed']} validated windows have elapsed and {m['anchored_windows_immature']} remain open. "
        f"Complete REST PR pagination was recorded for {m['rest_pr_complete_repos']} repositories. "
        f"The public GitHub repository PR list finished pagination for {m['public_pr_complete_repos']} repositories as an alternative. "
        f"Complete scoped REST commit history was recorded for {m['repos_with_rest_commit_history']} repositories. "
        f"{m['pr_rows_with_verified_complete_files']} PRs had independently verified complete file pagination. "
        "Public diffs and recent Atom-feed commits provide partial evidence. Recent-feed timestamps and missing parent lists "
        "are retained as source limitations.", "",
        "The REST quota and public route throttling limited collection. Per-repository details distinguish access errors, site "
        "pagination, the configured evidence budgets and unavailable associations. The verification record covers reviewed "
        "candidates within the retrieved window. It leaves unreviewed candidates ambiguous and keeps missing full-window "
        "outcomes empty. Without complete outcomes the current run cannot estimate the relationship between quality and fix counts. "
        "[GitHub REST limits](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api) · "
        "[GitHub commits endpoints](https://docs.github.com/en/rest/commits/commits)", "",
        f"The reconciliation ledger preserves the five earlier verified pilot changes. "
        f"**{m['included_prior_fixes']}** enter this scored cohort after exact spec and anchor checks.", "",
        "For the next pass, resume history with authenticated GitHub access, expand file and commit pagination, "
        "and adjudicate the remaining scoped candidates and implementation anchors before deriving complete outcome counts.", "",
        "## Deliverables", "",
        "- [Implementation mapping](focal_change_mapping.csv) and [traceability profile](spec_links_profile.csv)",
        "- [Repository PRs](repository_pr_inventory.csv) and [branch commits](repository_commit_inventory.csv)",
        "- [Candidate ledger](candidate_changes.csv), [confirmed changes](verified_followup_fixes.csv), and [ambiguous candidates](ambiguous_candidates.csv)",
        "- [Specification results](followup_fix_results.csv), [repository coverage](repository_coverage_audit.csv), and [specification coverage](focal_change_coverage.csv)",
        "- [Pilot reconciliation](pilot_fix_reconciliation.csv), [run manifest](run_manifest.json), and [replay instructions](REPRODUCE.md)",
        "- [Presentation chart](confirmed_followup_fixes.png) and [slide-ready summary](slide_summary.md)", "",
    ])
    (output / "followup_summary.md").write_text("\n".join(report), encoding="utf-8")
    slide = [
        "# SpecMine RQ1 | Follow-up fixes", "",
        f"- **{m['scored_specifications']} scored specifications** across **{m['repositories']} repositories**. "
        f"{m['mapping'].get('validated', 0)} have validated implementation anchors.",
        f"- **{sum(c.values())} screened candidates** yielded {c.get('confirmed', 0)} confirmed, "
        f"{c.get('unrelated', 0)} unrelated and {c.get('ambiguous', 0)} ambiguous changes.",
        f"- **{m['verified_full_window_counts']} complete 180-day outcome counts.** Partial GitHub coverage and unverified "
        "candidates leave full-window counts open.",
        "- Confirmed counts to date are lower bounds. The chart displays unresolved coverage separately from numeric counts.", "",
        "[Chart](confirmed_followup_fixes.png) · [Verification details](followup_summary.md)",
    ]
    (output / "slide_summary.md").write_text("\n".join(slide) + "\n", encoding="utf-8")


def chart(result, output):
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import pyplot as plt
    from matplotlib.patches import Patch

    fig, (ax, strip) = plt.subplots(2, 1, figsize=(13.3, 6.5), sharex=True,
                                    gridspec_kw={"height_ratios": [6, 0.7]})
    fig.patch.set_facecolor("#ffffff")
    fig.suptitle("Confirmed follow-up fixes by specification", x=0.088, y=0.95, ha="left",
                 fontsize=25, fontweight="bold", color="#162a36")
    fig.text(0.088, 0.87, "SpecMine RQ1  |  Calibrated cohort  |  180-day post-implementation window",
             fontsize=12, color="#4a5e6a")
    palette = {"complete": "#205946", "partial_history_or_review": "#d48027", "immature": "#51a8bd", "unanchored": "#b4beca"}
    colors = [palette[r["coverage_status"]] for r in result]
    complete = [(i, r["confirmed_fix_count_180d"]) for i, r in enumerate(result, 1) if r["confirmed_fix_count_180d"] is not None]
    partial = [(i, r["confirmed_fix_count_to_date"]) for i, r in enumerate(result, 1)
               if r["confirmed_fix_count_to_date"] is not None and r["confirmed_fix_count_180d"] is None]
    for points, color, marker in ((complete, palette["complete"], "o"), (partial, palette["partial_history_or_review"], "D")):
        if points:
            x, y = zip(*points)
            ax.scatter(x, y, s=90, c=color, marker=marker, zorder=4, edgecolors="white", linewidths=1.3)
    if len(partial) + len(complete) <= 4:
        for index, count in partial + complete:
            ax.annotate(result[index - 1]["repo_name"].split("/", 1)[-1], (index, count),
                        xytext=(12, 9), textcoords="offset points", fontsize=10, color="#324955")
    if not complete and not partial:
        ax.text(0.5, 0.52, "No attributable fixes verified in this scored cohort",
                transform=ax.transAxes, ha="center", fontsize=17, color="#324955")
    ax.set_ylabel("Confirmed fixes")
    ax.set_ylim(-0.25, max([y for _, y in complete + partial] + [1]) + 0.55)
    ax.yaxis.set_major_locator(plt.MaxNLocator(integer=True))
    ax.grid(axis="y", color="#e2e8ef")
    ax.spines[["top", "right"]].set_visible(False)
    strip.bar(range(1, len(result) + 1), [1] * len(result), color=colors, width=0.94)
    strip.set_yticks([])
    strip.spines[:].set_visible(False)
    strip.set_xlim(0.2, len(result) + 0.8)
    strip.set_xticks(sorted({1, len(result), *range(5, len(result) + 1, 5)}))
    strip.set_xlabel("Specification row in the results CSV")
    handles = [Patch(color=palette[key], label=label) for key, label in (
        ("complete", "Complete window and coverage"), ("partial_history_or_review", "Elapsed, history or review partial"),
        ("immature", "Window still open"), ("unanchored", "Implementation unverified"),
    )]
    fig.legend(handles=handles, loc="lower left", bbox_to_anchor=(0.08, 0.018), ncol=4, frameon=False, fontsize=10)
    fig.text(0.088, 0.105, "Dots show validated full-window counts. Diamonds show verified counts to date. "
             "Blank counts have no plotted marker.", fontsize=10.2, color="#4a5e6a")
    fig.subplots_adjust(left=0.088, right=0.965, top=0.78, bottom=0.24, hspace=0.08)
    fig.savefig(output / "confirmed_followup_fixes.png", dpi=200)
    fig.savefig(output / "confirmed_followup_fixes.svg")
    plt.close(fig)
