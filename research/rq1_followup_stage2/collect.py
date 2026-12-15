"""Capture structured GitHub and Git metadata for the six stage-one links."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
from urllib.request import Request, urlopen


HERE = Path(__file__).resolve().parent
SEEDS = HERE.parent / "rq1_followup_pilot.jsonl"
EVENTS = {
    "cross-referenced", "referenced", "connected", "disconnected",
    "reverted", "reopened", "closed",
}


def api_pages(repo, route):
    """Follow GitHub pagination links and discard prose in the projections."""
    url = f"https://api.github.com/repos/{repo}/{route}"
    headers = {"Accept": "application/vnd.github+json"}
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    while url:
        with urlopen(Request(url, headers=headers), timeout=45) as response:
            data = json.load(response)
            link = re.search(r'<([^>]+)>; rel="next"', response.headers.get("Link", ""))
        yield data
        url = link[1] if link else None


def pull_metadata(pr):
    keys = ("number", "id", "node_id", "merged_at", "merge_commit_sha", "html_url")
    return {key: pr[key] for key in keys} | {"base": pr["base"]["ref"]}


def event_metadata(event):
    issue = (event.get("source") or {}).get("issue") or {}
    return {
        "event": event["event"], "at": event.get("created_at"),
        "commit_sha": event.get("commit_id"), "commit_url": event.get("commit_url"),
        "source_url": issue.get("html_url"), "source_number": issue.get("number"),
        "event_url": event.get("url"),
    }


def git_history(clone, implementation, head):
    def git(*args):
        return subprocess.check_output(
            ["git", "-C", str(clone), *args], encoding="utf-8"
        )

    chain = git("log", "--first-parent", "--format=%H", head).splitlines()
    if implementation not in chain:
        raise ValueError(f"{implementation} is outside the first-parent chain of {head}")
    # Use the first-parent net delta at every landed integration, including merges.
    # At 100% similarity, rename detection compares object IDs and needs no code blobs.
    log = git(
        "log", "--first-parent", "--diff-merges=first-parent", "-r",
        "--name-status", "-z", "--find-renames=100%",
        "--format=%x1e%H%x09%P%x09%cI%x00", f"{implementation}..{head}", "--",
    )
    changes = []
    for record in log.split("\x1e")[1:]:
        header, _, body = record.partition("\x00")
        sha, parents, at = header.strip().split("\t")
        tokens = iter(body.lstrip("\x00\n").rstrip("\x00").split("\x00"))
        paths = []
        for status in tokens:
            if not status:
                continue
            if not re.fullmatch(r"[ACDMRTUXB][0-9]*", status):
                raise ValueError(f"Unexpected Git name-status entry {status!r} at {sha}")
            first = next(tokens)
            second = next(tokens) if status[0] in "RC" else None
            paths.append([status, first, second])
        changes.append({"sha": sha, "parents": parents.split(), "at": at, "paths": paths})
    return list(reversed(changes))


def capture(seed, git_root, cache):
    repo = seed["repo_name"]
    key = repo.replace("/", "__")
    output = cache / f"{key}.json"
    if output.exists():
        return
    origin = seed["implementation_candidates"][0]
    number = origin["pr_number"]
    impl = pull_metadata(next(api_pages(repo, f"pulls/{number}")))
    if (impl["id"], impl["merge_commit_sha"], impl["merged_at"], impl["base"]) != (
        origin["github_pr_id"], origin["merge_sha"], origin["merged_at"], origin["base_branch"]
    ):
        raise ValueError(f"Upstream implementation metadata changed for {repo}#{number}")
    prs = []
    for page in api_pages(repo, "pulls?state=closed&sort=created&direction=desc&per_page=100"):
        prs.extend(pull_metadata(pr) for pr in page if pr.get("merged_at"))
    def timeline(issue_number):
        return [
            event_metadata(event)
            for page in api_pages(repo, f"issues/{issue_number}/timeline?per_page=100")
            for event in page if event["event"] in EVENTS
        ]

    events = timeline(number)
    issue_numbers = {
        event["source_number"] for event in events
        if (event["source_url"] or "").lower().startswith(f"https://github.com/{repo}/issues/".lower())
        and event["source_number"] is not None
    }
    issue_events = {str(issue): timeline(issue) for issue in sorted(issue_numbers)}
    event_commits = {
        event["commit_sha"] for thread in [events, *issue_events.values()] for event in thread
        if event["commit_sha"] and event["event"] in {"referenced", "closed", "reverted"}
    }
    reference_associations = {
        sha: [
            pull_metadata(pr) for page in api_pages(repo, f"commits/{sha}/pulls?per_page=100")
            for pr in page if pr.get("merged_at")
        ]
        for sha in sorted(event_commits)
    }
    history = git_history(git_root / key, impl["merge_commit_sha"], seed["scanned_branch_head_sha"])
    snapshot = {
        "seed": seed, "implementation": impl, "pulls": prs, "timeline": events,
        "linked_issues": issue_events, "reference_associations": reference_associations,
        "history": history,
        "metadata_source": "paginated REST PR list and timelines",
        "collected_at": datetime.now(timezone.utc).isoformat(),
    }
    output.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
    print(f"{repo}#{number}: {len(prs)} merged PR records, {len(events)} timeline events, "
          f"{len(history)} first-parent commits after implementation", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--git-root", type=Path, required=True, help="Directory of bare repo clones")
    parser.add_argument("--cache", type=Path, required=True, help="Writable metadata cache directory")
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    rows = [json.loads(line) for line in SEEDS.read_text(encoding="utf-8").splitlines()]
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(
            lambda row: capture(row, args.git_root, args.cache),
            (row for row in rows if row["implementation_status"] == "confirmed"),
        ))


if __name__ == "__main__":
    main()
