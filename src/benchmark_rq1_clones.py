"""Benchmark scoped, disposable Git clones on validated RQ1 implementation PRs."""

from argparse import ArgumentParser
from datetime import timedelta
import json
from bisect import bisect_left
import os
from pathlib import Path
import re
from statistics import median
import subprocess
import tempfile
from time import perf_counter

from followup_fix_detection import ROOT, SCORE_COLUMNS, SCORES, write_csv, write_json
from rq1_github import stamp, utc
from rq1_mapping import numbers_in, read_csv
from rq1_outputs import scope_for


COHORT_RUN = ROOT / "outputs/followup_fix_detection_2026-11-16"
PRIOR_PILOT = ROOT / "research/rq1_followup_verification/candidate_verification.csv"
CONTROL_PRS = {
    ("BlackBeltTechnology/pi-agent-dashboard", 10),
    ("dynatrace-oss/dtwiz", 13),
}
FIX_WORD = re.compile(r"\b(fix(?:es|ed)?|bugs?|regression|repair|revert|correct)\b", re.I)
STAGE_FIELDS = ("clone_seconds", "history_seconds", "sample_patch_seconds", "cleanup_seconds")


def benchmark_inputs():
    scores = {s["spec_id"]: s for s in read_csv(SCORES)}
    prior = read_csv(PRIOR_PILOT)
    known = {}
    for r in prior + read_csv(COHORT_RUN / "verified_followup_fixes.csv"):
        if r["classification"] != "confirmed":
            continue
        spec_id = r.get("spec_id") or r["focal_change_id"]
        number = r.get("verified_pr_number") or r.get("pr_number")
        key = f"pr:{number}" if number else f"commit:{r['integration_sha']}"
        known.setdefault(spec_id, {})[r["integration_sha"]] = {
            "key": key, "time": r.get("verified_pr_merged_at") or r.get("timestamp") or r["integration_at"],
            "url": r.get("candidate_url") or r["url"],
            "justification": r["justification"],
        }

    cases = []
    for m in json.loads((COHORT_RUN / "mapping_checkpoint.json").read_text(encoding="utf-8")):
        implementations = m["validated_implementation"]
        if len(implementations) != 1 or implementations[0]["kind"] != "pr":
            continue
        p = implementations[0]
        cases.append({
            "spec_id": m["spec_id"], "tool": p["tool"], "repo_name": m["repo_name"], "change_dir": m["change_dir"],
            "source": "scored_cohort", "pr_number": p["number"], "github_pr_id": p["github_pr_id"],
            "merge_sha": p["merge_sha"], "merge_at": p["merged_at"],
            "base_branch": p.get("landed_branch") or p["base_branch"],
            "tracked_paths": sorted(scope_for(m)), "known_fixes": known.get(m["spec_id"], {}),
            **{key: scores[m["spec_id"]][key] for key in SCORE_COLUMNS[:4]},
        })

    pilot = ROOT / "research/rq1_followup_pilot.jsonl"
    for line in pilot.read_text(encoding="utf-8").splitlines():
        m = json.loads(line)
        p = m["implementation_candidates"][0]
        if (m["repo_name"], p["pr_number"]) not in CONTROL_PRS:
            continue
        paths = p["matched_task_paths"]
        if m["implementation_status"] != "confirmed" or not paths:
            raise ValueError(f"Invalid control {m['spec_id']}")
        cases.append({
            "spec_id": m["spec_id"], "tool": p["release_tool"], "repo_name": m["repo_name"], "change_dir": m["change_dir"],
            "source": "previous_pilot_control", "pr_number": p["pr_number"], "github_pr_id": p["github_pr_id"],
            "merge_sha": p["merge_sha"], "merge_at": p["merged_at"], "base_branch": p["base_branch"],
            "tracked_paths": paths, "known_fixes": known.get(m["spec_id"], {}),
            **dict.fromkeys(SCORE_COLUMNS[:4]),
        })
    if len(cases) != 10 or len({(c["repo_name"], c["pr_number"]) for c in cases}) != 10:
        raise ValueError(f"Expected ten distinct implementation PRs, got {len(cases)}")
    return cases


def git(args, timeout):
    argv = ["git", "-c", "gc.auto=0", "-c", "maintenance.auto=false", *args]
    env = os.environ | {"GIT_TERMINAL_PROMPT": "0", "GIT_LFS_SKIP_SMUDGE": "1"}
    result = subprocess.run(argv, capture_output=True, timeout=timeout, env=env)
    if result.returncode:
        error = result.stderr.decode("utf-8", "replace").strip()
        raise RuntimeError(error[-1400:] or f"Git returned {result.returncode}")
    return result.stdout, result.stderr.decode("utf-8", "replace")


def disk_bytes(root):
    return sum(file.stat().st_size for file in root.rglob("*") if file.is_file())


def path_records(body):
    parts = iter(body.lstrip("\x00\n").rstrip("\x00").split("\x00"))
    for status in parts:
        if not status:
            continue
        if not re.fullmatch(r"[ACDMRTUXB][0-9]*", status):
            raise ValueError(f"Unexpected Git name-status record {status!r}")
        old = next(parts)
        new = next(parts) if status[0] in "RC" else None
        yield status, old, new


def scan(case, raw, start, observed, use_message_body=False):
    tracked = set(case["tracked_paths"])
    hits = []
    n = 0
    confirmed = {}
    # Git returns newest first. Walk forward to carry exact rename lineage.
    for record in reversed(raw.decode("utf-8", "replace").split("\x1e")[1:]):
        header, _, body = record.partition("\x00")
        sha, parents, at, message = header.rstrip("\n").split("\t", 3)
        subject = " ".join(message.split("\n", 1)[0].splitlines())
        date = utc(at)
        paths = list(path_records(body))
        overlap = sorted({p for _, old, new in paths for p in (old, new) if p in tracked})
        for status, old, new in paths:
            if status.startswith("R") and old in tracked:
                tracked.remove(old)
                tracked.add(new)
        known = case["known_fixes"].get(sha)
        landing = utc(known["time"]) if known else date
        if not start < landing <= observed:
            continue
        n += 1
        reference_text = message if use_message_body else subject
        mention = (case["pr_number"] in numbers_in(case["repo_name"], reference_text)
                   or (use_message_body and any(
                       sha[:12] in reference_text for sha in (case["merge_sha"], case.get("original_anchor_sha")) if sha
                   )))
        if not (overlap or mention or known):
            continue
        if known:
            confirmed[known["key"]] = known["url"]
        hits.append({
            "spec_id": case["spec_id"], "tool": case["tool"], "repo_name": case["repo_name"],
            "implementation_pr_number": case["pr_number"], "candidate_sha": sha,
            "first_parent_sha": parents.split()[0], "candidate_at": stamp(landing),
            "timestamp_source": "previously verified landing time" if known else "Git committer time",
            "subject": subject, "overlapping_paths": json.dumps(overlap, ensure_ascii=False),
            "implementation_pr_mention": mention,
            "corrective_word_in_subject": bool(FIX_WORD.search(subject)),
            "classification": "confirmed_from_prior_review" if known else "needs_review",
            "verified_fix_identity": known["key"] if known else "",
            "evidence_url": known["url"] if known else f"https://github.com/{case['repo_name']}/commit/{sha}",
            "prior_review_justification": known["justification"] if known else "",
        })
    return n, hits, confirmed


def integrate_single_commit(clone, original, chain):
    def includes_original(revision):
        result = subprocess.run(
            ["git", "-C", str(clone), "merge-base", "--is-ancestor", original, revision],
            capture_output=True, timeout=10,
        )
        if result.returncode not in (0, 1):
            raise ValueError(result.stderr.decode("utf-8", "replace").strip())
        return result.returncode == 0

    index = bisect_left(chain, True, key=includes_original)
    if index == len(chain):
        raise ValueError("Implementation is outside the target branch history")
    landed = chain[index]
    contents, _ = git(["-C", str(clone), "rev-list", f"{landed}^..{landed}"], 20)
    if set(contents.decode().splitlines()) != {original, landed}:
        raise ValueError("Branch merge integrates other commits alongside the implementation")
    timestamp, _ = git(["-C", str(clone), "show", "-s", "--format=%cI", landed], 20)
    return landed, utc(timestamp.decode().strip())


def run_case(case, scratch, cutoff, timeout, sample_count, on_history=None):
    start = utc(case["merge_at"])
    end = start + timedelta(days=180)
    observed = min(cutoff, end)
    row = {
        **{key: value for key, value in case.items() if key not in {"tracked_paths", "known_fixes"}},
        "observation_end": stamp(end), "observed_through": stamp(observed),
        "window_elapsed_at_cutoff": end <= cutoff,
        "tracked_path_count": len(case["tracked_paths"]),
        **dict.fromkeys(STAGE_FIELDS),
        "total_seconds": None, "clone_bytes": None, "bytes_after_sample": None, "head_sha": None,
        "history_integrations": None, "screened_candidates": None, "patch_samples": 0,
        "sample_patch_bytes": 0, "patch_sample_shas": "[]", "confirmed_fix_ids": "[]",
        "confirmed_fix_count_to_date": None, "confirmed_fix_count_180d": None, "clone_removed": False,
        "status": "partial", "note": "",
    }
    hits = []
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", case["repo_name"], re.ASCII):
        raise ValueError(f"Unexpected GitHub slug {case['repo_name']!r}")
    parent = scratch.resolve()
    folder = tempfile.TemporaryDirectory(prefix="case-", dir=parent)
    case_root = Path(folder.name).resolve()
    if case_root.parent != parent:
        raise ValueError(f"Temporary clone target escaped {parent}")
    clone = case_root / "repo.git"
    began = perf_counter()
    clock = began
    stage = "clone_seconds"
    try:
        _, stderr = git([
            "clone", "--bare", "--single-branch", "--no-tags", "--filter=blob:none",
            "--branch", case["base_branch"], f"https://github.com/{case['repo_name']}.git", str(clone),
        ], timeout)
        row["clone_seconds"] = perf_counter() - clock
        row["clone_bytes"] = disk_bytes(clone)
        if "filtering not recognized" in stderr.lower():
            row["note"] = "The server ignored the blob filter."
        clock = perf_counter()
        stage = "history_seconds"
        head_bytes, _ = git(["-C", str(clone), "rev-parse", "HEAD"], 20)
        head = head_bytes.decode().strip()
        row["head_sha"] = head
        chain, _ = git(["-C", str(clone), "log", "--first-parent", "--format=%H", "--reverse", head], 45)
        first_parent = chain.decode().splitlines()
        if case["merge_sha"] not in first_parent:
            if not on_history or case.get("implementation_kind") != "commit":
                raise ValueError("Recorded implementation merge is outside this branch's first-parent history")
            original = case["merge_sha"]
            landed, start = integrate_single_commit(clone, original, first_parent)
            end = start + timedelta(days=180)
            observed = min(cutoff, end)
            case = {**case, "merge_sha": landed, "merge_at": stamp(start), "original_anchor_sha": original,
                    "implementation_kind": "branch_merge"}
            row.update(
                merge_sha=landed, merge_at=stamp(start), original_anchor_sha=original, implementation_kind="branch_merge",
                observation_end=stamp(end), observed_through=stamp(observed), window_elapsed_at_cutoff=end <= cutoff,
            )
        message_format = "%B" if on_history else "%s"
        body, _ = git([
            "-C", str(clone), "log", "--first-parent", "--diff-merges=first-parent",
            "--find-renames=100%", "-r", "--name-status", "-z",
            f"--format=%x1e%H%x09%P%x09%cI%x09{message_format}%x00", f"{case['merge_sha']}..{head}", "--",
        ], 100)
        n, hits, known = scan(case, body, start, observed, use_message_body=bool(on_history))
        row.update(
            history_seconds=perf_counter() - clock, history_integrations=n, screened_candidates=len(hits),
            confirmed_fix_ids=json.dumps(sorted(known)), confirmed_fix_count_to_date=len(known) or None,
            status="history_screened",
        )
        clock = perf_counter()
        stage = "sample_patch_seconds"
        samples = sorted(
            (h for h in hits if json.loads(h["overlapping_paths"])),
            key=lambda h: (h["classification"] != "confirmed_from_prior_review",
                           not h["implementation_pr_mention"], not h["corrective_word_in_subject"],
                           h["candidate_at"]),
        )[:sample_count]
        sample_shas = []
        for candidate in samples:
            # A single focal path measures lazy blob fetch separately from downloading Git history.
            path = json.loads(candidate["overlapping_paths"])[0]
            patch, _ = git([
                "-C", str(clone), "diff", "--no-ext-diff", "--no-renames",
                candidate["first_parent_sha"], candidate["candidate_sha"], "--", path,
            ], 40)
            row["sample_patch_bytes"] += len(patch)
            sample_shas.append(candidate["candidate_sha"])
            row["patch_samples"] = len(sample_shas)
            row["patch_sample_shas"] = json.dumps(sample_shas)
        if samples:
            row["sample_patch_seconds"] = perf_counter() - clock
        row["bytes_after_sample"] = disk_bytes(clone)
        if on_history:
            on_history(case, clone, row, hits)
    except (RuntimeError, ValueError, OSError, subprocess.TimeoutExpired) as error:
        row[stage] = perf_counter() - clock
        row["status"] = "patch_sample_partial" if stage == "sample_patch_seconds" else "blocked"
        message = f"Git command timed out after {error.timeout}s" if isinstance(error, subprocess.TimeoutExpired) else str(error)
        row["note"] = " ".join(filter(None, (row["note"], message)))
    finally:
        clock = perf_counter()
        # Delete only the TemporaryDirectory created directly under this run's scratch root.
        if case_root.resolve().parent != parent:
            raise ValueError(f"Refusing cleanup outside {parent}")
        folder.cleanup()
        row["cleanup_seconds"] = perf_counter() - clock
        row["clone_removed"] = not case_root.exists()
        row["total_seconds"] = perf_counter() - began
    for name in (*STAGE_FIELDS, "total_seconds"):
        if row[name] is not None:
            row[name] = round(row[name], 3)
    return row, hits


def report(rows, cutoff, out):
    scanned = [r for r in rows if r["status"] in {"history_screened", "patch_sample_partial"}]
    times = [r["total_seconds"] for r in scanned]
    clones = [r["clone_bytes"] for r in rows if r["clone_bytes"] is not None]
    lines = [
        "# RQ1 temporary clone benchmark", "",
        f"Ten implementation PRs were scheduled. {len(scanned)} completed history screening. "
        f"The observation cutoff was {stamp(cutoff)}.", "",
    ]
    if times:
        lines.extend([
            f"Successful cases took **{median(times):.2f} seconds median**, "
            f"**{min(times):.2f} to {max(times):.2f} seconds**, including cleanup. "
            f"The sequential elapsed sum for all attempts was **{sum(r['total_seconds'] for r in rows):.2f} seconds**.",
            f"The largest initial clone occupied **{max(clones) / 2**20:.2f} MiB**. "
            "Reported sizes measure the local Git database on disk.", "",
            f"The scan found **{sum(r['screened_candidates'] for r in scanned)} candidate integrations** "
            f"and recovered **{sum(r['confirmed_fix_count_to_date'] or 0 for r in scanned)} previously confirmed fixes**. "
            f"The 180-day window had elapsed for {sum(r['window_elapsed_at_cutoff'] for r in scanned)} screened cases.", "",
        ])
    lines.extend([
        "| Implementation | Clone s | History s | Patch sample s | Cleanup s | Clone MiB | Total s | Candidates |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ])
    for r in rows:
        def fmt(value):
            return f"{value:.2f}" if value is not None else "—"
        lines.append(
            f"| {r['repo_name']} #{r['pr_number']} | {fmt(r['clone_seconds'])} | {fmt(r['history_seconds'])} | "
            f"{fmt(r['sample_patch_seconds'])} | {fmt(r['cleanup_seconds'])} | "
            f"{fmt(r['clone_bytes'] / 2**20 if r['clone_bytes'] is not None else None)} | "
            f"{fmt(r['total_seconds'])} | {r['screened_candidates'] if r['screened_candidates'] is not None else '—'} |"
        )
    lines.extend([
        "", "## What the benchmark measures", "",
        "Git clones one base branch with commit and tree history, omits tags and file blobs initially, "
        "and creates no working checkout. A first-parent scan retrieves path changes, exact-content renames "
        "and implementation PR mentions. Git fetches a sample patch's blobs on demand. "
        "Each temporary clone is removed before the next case starts.", "",
        "The CSV uses the existing four calibrated scores for scored cases. The two previously reviewed control PRs "
        "exercise retrieval and timing and have blank score fields.", "",
        "## Counting a follow-up fix", "",
        "Count a change when the evidence identifies a defect introduced by the focal implementation and shows that the "
        "later integration repairs or reverts that exact behavior within 180 days after the implementation merge. "
        "A merged PR counts once, including its member commits. A separately landed commit counts once by SHA when "
        "its standalone status has been verified. File overlap and references retrieve candidates, and corrective "
        "language helps prioritize patch review.", "",
        "The benchmark reuses independently adjudicated fixes only when their verified landed SHA is found in the target "
        "branch window. Git committer time is a proxy for other integrations. The benchmark times a sample patch fetch, "
        "while complete causal review and PR or issue reconciliation require separate work. Full-window counts are "
        "blank because the benchmark is a coverage and timing check.", "",
        "[Timing and score CSV](clone_benchmark.csv) · [Candidate SHA ledger](clone_candidates.csv)",
    ])
    (out / "BENCHMARK.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "outputs/rq1_clone_benchmark_2026-11-16")
    parser.add_argument("--as-of", default="2026-11-16T05:00:00Z")
    parser.add_argument("--clone-timeout", type=int, default=120)
    parser.add_argument("--sample-patches", type=int, default=1)
    args = parser.parse_args()
    if args.clone_timeout < 1 or args.sample_patches < 0:
        parser.error("Use a positive clone timeout and a nonnegative number of patch samples")
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    cutoff = utc(args.as_of)
    cases = benchmark_inputs()
    write_json(out / "benchmark_manifest.json", {
        "cases": cases, "as_of": stamp(cutoff), "clone_timeout": args.clone_timeout,
        "sample_patches": args.sample_patches, "clone_flags": ["--bare", "--single-branch", "--no-tags", "--filter=blob:none"],
        "git_version": git(["--version"], 10)[0].decode().strip(),
    })
    rows, candidates = [], []
    with tempfile.TemporaryDirectory(prefix="specmine-clone-benchmark-") as scratch:
        scratch_path = Path(scratch).resolve()
        if scratch_path.parent != Path(tempfile.gettempdir()).resolve():
            raise ValueError(f"Unexpected temporary root {scratch_path}")
        for index, case in enumerate(cases, 1):
            row, hits = run_case(case, scratch_path, cutoff, args.clone_timeout, args.sample_patches)
            rows.append(row)
            candidates.extend(hits)
            write_csv(out / "clone_benchmark.csv", rows)
            write_csv(out / "clone_candidates.csv", candidates, None if candidates else (
                "spec_id", "tool", "repo_name", "implementation_pr_number", "candidate_sha", "classification",
            ))
            print(f"{index}/10 {case['repo_name']}#{case['pr_number']}: {row['status']} "
                  f"in {row['total_seconds']:.2f}s; cleaned={row['clone_removed']}", flush=True)
    report(rows, cutoff, out)


if __name__ == "__main__":
    main()
