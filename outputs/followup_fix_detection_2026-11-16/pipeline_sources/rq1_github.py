"""Checkpointed read-only GitHub access for RQ1. No repository clones."""

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from hashlib import sha256
from html import unescape
from threading import Lock
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen
import json
import os
import re
import shutil
import subprocess
import time
import uuid
from xml.etree import ElementTree


API = "https://api.github.com"
WEB = "https://github.com"


class FetchError(RuntimeError):
    pass


def utc(value):
    return datetime.fromisoformat(value).astimezone(timezone.utc) if value else None


def stamp(value):
    return value.isoformat().replace("+00:00", "Z") if value else None


def plain(fragment):
    return unescape(re.sub(r"<[^>]*>", " ", fragment or "")).strip()


def credential():
    token = os.getenv("GH_TOKEN") or os.getenv("GITHUB_TOKEN")
    if token:
        return token, "environment"
    if shutil.which("gh"):
        try:
            result = subprocess.run(
                ["gh", "auth", "token", "--hostname", "github.com"],
                capture_output=True, encoding="utf-8", timeout=10,
            )
            if result.returncode == 0 and result.stdout.strip():
                return result.stdout.strip(), "gh"
        except (OSError, subprocess.TimeoutExpired):
            pass
    return None, "unauthenticated"


class GitHub:
    def __init__(self, cache, budget, offline=False):
        self.cache = cache
        cache.mkdir(parents=True, exist_ok=True)
        self.token, self.auth_mode = (None, "offline") if offline else credential()
        self.offline = offline
        self.budget = budget
        self.api_count = self.web_count = self.cache_hits = 0
        self.remaining = self.api_block = None
        self.errors = []
        self.lock = Lock()
        self.web_blocks = {}

    def request(self, url):
        api = url.startswith(API + "/")
        family = (
            "public-patches" if url.startswith("https://patch-diff.githubusercontent.com/")
            else "atom" if url.endswith(".atom")
            else "commits" if re.search(r"github\.com/[^/]+/[^/]+/commits/", url)
            else "pulls" if "/pulls?" in url else "detail"
        )
        if self.offline:
            raise FetchError(f"offline cache miss: {url}")
        headers = {"User-Agent": "SpecMine-RQ1-research", "Accept": "application/vnd.github+json" if api else "*/*"}
        for attempt in range(3):
            with self.lock:
                if api:
                    if self.api_block:
                        raise FetchError(self.api_block)
                    if self.api_count >= self.budget:
                        raise FetchError(f"REST run budget exhausted ({self.budget})")
                    self.api_count += 1
                else:
                    if family in self.web_blocks:
                        raise FetchError(self.web_blocks[family])
                    self.web_count += 1
            try:
                request = Request(url, headers=headers)
                if api and self.token:
                    request.add_unredirected_header("Authorization", f"Bearer {self.token}")
                with urlopen(request, timeout=18) as response:
                    data = response.read().decode("utf-8", "replace")
                    remaining = response.headers.get("X-RateLimit-Remaining")
                    if api and remaining is not None:
                        with self.lock:
                            self.remaining = int(remaining)
                            if not self.remaining:
                                self.api_block = f"REST quota exhausted; reset epoch={response.headers.get('X-RateLimit-Reset')}"
                    return data, response.headers.get("Link", "")
            except HTTPError as error:
                wait = error.headers.get("Retry-After")
                if not api and error.code == 429:
                    detail = f"Public GitHub {family} route rate limit HTTP 429; Retry-After={wait}"
                    with self.lock:
                        self.web_blocks[family] = detail
                    raise FetchError(detail) from None
                if api and error.code in (403, 429) and (
                    wait or error.headers.get("X-RateLimit-Remaining") == "0"
                ):
                    if wait and wait.isdigit() and int(wait) <= 15 and attempt < 2:
                        time.sleep(int(wait))
                        continue
                    with self.lock:
                        self.api_block = f"REST rate limit HTTP {error.code}; Retry-After={wait}; reset epoch={error.headers.get('X-RateLimit-Reset')}"
                    raise FetchError(self.api_block) from None
                if error.code not in (408, 429, 500, 502, 503, 504) or (
                    wait and (not wait.isdigit() or int(wait) > 15)
                ):
                    raise FetchError(f"HTTP {error.code}: {url}") from None
                time.sleep(int(wait) if wait else 2 ** attempt)
            except (URLError, TimeoutError, OSError):
                time.sleep(2 ** attempt)
        raise FetchError(f"transient requests failed: {url}")

    def cached(self, kind, url, project):
        key = sha256(f"{kind}:{url}".encode()).hexdigest()
        path = self.cache / f"{key}.json"
        if path.exists():
            with self.lock:
                self.cache_hits += 1
            return json.loads(path.read_text(encoding="utf-8"))["data"]
        try:
            body, links = self.request(url)
            data = project(body, links)
        except (FetchError, ValueError, KeyError, TypeError) as error:
            detail = str(error) if isinstance(error, FetchError) else f"Unexpected {kind} payload: {url}"
            with self.lock:
                self.errors.append({"kind": kind, "url": url, "error": detail})
            raise FetchError(detail) from None
        temp = path.with_suffix(f".{uuid.uuid4().hex}.tmp")
        envelope = {"kind": kind, "url": url, "fetched_at": stamp(datetime.now(timezone.utc)), "data": data}
        temp.write_text(json.dumps(envelope, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        temp.replace(path)
        return data

    def api_pages(self, route_name, project, cap=None):
        url = f"{API}/{route_name.lstrip('/')}"
        pages = 0
        while url:
            if cap is not None and pages >= cap:
                raise FetchError(f"REST pagination cap reached: {route_name}")
            def parse(body, links):
                pager = re.search(r'<([^>]+)>; rel="next"', links)
                next_url = pager[1] if pager else None
                if next_url and not next_url.startswith(API + "/"):
                    raise ValueError("invalid REST cursor")
                return {"rows": [project(row) for row in json.loads(body)], "next": next_url}
            page = self.cached("rest", url, parse)
            pages += 1
            yield from page["rows"]
            url = page["next"]

    def web_history(self, repo, ref="HEAD", path=None, lower=None, upper=None, cap=1):
        route_name = f"{WEB}/{repo}/commits/{quote(ref, safe='')}"
        if path:
            route_name += f"/{quote(path, safe='/')}"
        query = {key: value for key, value in (("since", lower), ("until", upper)) if value}
        data = {"items": [], "complete": False, "default_branch": None, "head": None, "error": None}
        for _ in range(cap):
            url = route_name + ("?" + urlencode(query) if query else "")
            try:
                page = self.cached("web_history", url, parse_history)
            except FetchError as error:
                data["error"] = str(error)
                break
            data["default_branch"] = page["default_branch"]
            data["head"] = page["head"]
            data["items"].extend(page["items"])
            if not page["cursor"]:
                data["complete"] = not page["timed_out"]
                break
            query["after"] = page["cursor"]
        else:
            data["error"] = f"Public commit history page cap reached ({cap})"
        return data

    def web_prs(self, repo, start, end, cap):
        q = f"is:pr is:merged merged:{start.date()}..{end.date()} sort:created-asc"
        data = {"items": [], "complete": False, "total": None, "error": None}
        for page in range(1, cap + 1):
            url = f"{WEB}/{repo}/pulls?" + urlencode({"q": q, "page": page})
            try:
                result = self.cached("web_pr_list", url, parse_pr_list)
            except FetchError as error:
                data["error"] = str(error)
                break
            data["total"] = result["total"]
            data["items"].extend(result["items"])
            if page >= result["pages"]:
                data["complete"] = len({row["number"] for row in data["items"]}) == data["total"]
                if not data["complete"]:
                    data["error"] = "Public list PR count disagrees with reported total"
                break
        else:
            data["error"] = f"Public PR list page cap reached ({cap})"
        return data

    def web_pr(self, repo, number):
        return self.cached("web_pr", f"{WEB}/{repo}/pull/{number}", parse_pr)

    def web_commit(self, repo, sha):
        return self.cached("web_commit", f"{WEB}/{repo}/commit/{sha}", parse_commit)

    def web_repo(self, repo):
        def parse(body, _):
            layout = route(body, "codeViewLayoutRoute")
            return {"default_branch": layout["repo"]["defaultBranch"], "head": layout["refInfo"]["currentOid"]}
        return self.cached("web_repo", f"{WEB}/{repo}", parse)

    def web_issue(self, repo, number):
        url = f"{WEB}/{repo}/issues/{number}"
        def parse(body, _):
            item = route(body, "issueViewerRoute")["data"]["repository"]["issue"]
            return {
                "number": item["number"], "title": item["title"], "body": item.get("body"),
                "state": item.get("state"), "created_at": item.get("createdAt"), "url": url,
            }
        return self.cached("web_issue", url, parse)

    def diff(self, repo, locator):
        if locator.startswith("pull/"):
            old_url = f"{WEB}/{repo}/{locator}.diff"
            old_cache = self.cache / f"{sha256(f'diff:{old_url}'.encode()).hexdigest()}.json"
            url = old_url if old_cache.exists() else f"https://patch-diff.githubusercontent.com/raw/{repo}/{locator}.diff"
        else:
            url = f"{WEB}/{repo}/{locator}.diff"
        return self.cached("diff", url, parse_diff)

    def pr_patch_commits(self, repo, number):
        url = f"https://patch-diff.githubusercontent.com/raw/{repo}/pull/{number}.patch"
        def parse(text, _):
            parsed = []
            for part in re.split(r"(?m)(?=^From [a-f0-9]{40} Mon Sep )", text):
                match = re.match(r"From ([a-f0-9]{40}) Mon Sep ", part)
                if not match:
                    continue
                headers = part.split("\n\n", 1)[0]
                subject = re.search(r"(?m)^Subject:\s*(.+)$", headers)
                authored = re.search(r"(?m)^Date:\s*(.+)$", headers)
                parsed.append({
                    "sha": match[1], "message": subject[1].strip() if subject else None,
                    "authored_at": stamp(parsedate_to_datetime(authored[1]).astimezone(timezone.utc)) if authored else None,
                })
            if not parsed:
                raise ValueError("no PR patch commit headers")
            return parsed
        return self.cached("pr_mbox_headers", url, parse)

    def branch_atom(self, repo, branch):
        url = f"{WEB}/{repo}/commits/{quote(branch, safe='')}.atom"
        def parse(text, _):
            ns = {"a": "http://www.w3.org/2005/Atom"}
            try:
                data = ElementTree.fromstring(text)
            except ElementTree.ParseError as error:
                raise ValueError("invalid public commit feed") from error
            result = []
            for entry in data.findall("a:entry", ns):
                identity = entry.findtext("a:id", namespaces=ns) or ""
                match = re.search(r"[0-9a-f]{40}$", identity)
                if not match:
                    continue
                sha = match[0]
                result.append({
                    "sha": sha,
                    "committed_at": stamp(utc(entry.findtext("a:updated", namespaces=ns))),
                    "timestamp_source": "GitHub Atom updated",
                    "message": (entry.findtext("a:title", namespaces=ns) or "").strip(),
                    "parents": None, "url": f"{WEB}/{repo}/commit/{sha}",
                })
            return result
        return self.cached("branch_atom", url, parse)


def route(body, key):
    for match in re.finditer(
        r'<script type="application/json" data-target="react-app\.embeddedData">(.*?)</script>', body, re.S
    ):
        payload = json.loads(match[1]).get("payload") or {}
        if key in payload:
            return payload[key]
    raise ValueError(f"GitHub page omitted {key}")


def parse_history(body, _):
    data = route(body, "commitsRefRoute")
    pager = data["filters"]["pagination"] or {}
    return {
        "default_branch": data["repo"]["defaultBranch"], "head": data["refInfo"]["currentOid"],
        "timed_out": bool(data.get("timedOutMessage")),
        "cursor": pager.get("endCursor") if pager.get("hasNextPage") else None,
        "items": [{
            "sha": c["oid"], "authored_at": stamp(utc(c.get("authoredDate"))),
            "committed_at": stamp(utc(c.get("committedDate"))),
            "message": "\n".join(filter(None, (c["shortMessage"], plain(c.get("bodyMessageHtml"))))),
            "parents": None, "url": WEB + c["url"],
        } for group in data["commitGroups"] for c in group["commits"]],
    }


def parse_pr_list(body, _):
    data = route(body, "repoPullsDashboardContentRoute")
    return {"pages": data["totalPages"], "total": data["totalCount"], "items": [{
        "number": p["number"], "github_pr_id": int(p["id"]), "title": p["title"],
        "created_at": p["createdAt"], "merged_at": p["mergedAt"],
        "head_sha": p["headSha"], "url": p["permalink"], "state": "merged",
    } for p in data["results"] if p.get("mergedAt")]}


def parse_pr(body, _):
    p = route(body, "pullRequestsLayoutRoute")["pullRequest"]
    match = re.search(r'<(?:div|td)[^>]*class="[^"]*comment-body[^"]*"[^>]*>(.*?)</(?:td|div)>', body, re.S)
    return {
        "number": p["number"], "github_pr_id": int(p["id"]), "title": p["title"],
        "body": plain(match[1]) if match else None, "state": p["state"].lower(),
        "created_at": p["createdTime"], "merged_at": p.get("mergedTime"), "merge_sha": p.get("mergeCommitSha"),
        "base_branch": p.get("baseBranch"), "head_branch": p.get("headBranch"), "head_sha": p.get("headSha"),
        "commit_count": p.get("commitsCount"),
    }


def parse_commit(body, _):
    c = route(body, "commitRoute")["commit"]
    return {
        "sha": c["oid"], "parents": c["parents"], "committed_at": stamp(utc(c["committedDate"])),
        "timestamp_source": "GitHub commit committer timestamp",
        "message": "\n".join(filter(None, (
            c.get("shortMessage") or plain(c.get("shortMessageMarkdown")) or plain(c.get("shortMessageMarkdownLink")),
            plain(c.get("bodyMessageHtml")),
        ))),
    }


def parse_diff(body, _):
    if not body.startswith(("diff --git ", "From ")):
        raise ValueError("missing diff headers")
    files = []
    for section in re.split(r"(?m)(?=^diff --git )", body):
        if not section.startswith("diff --git "):
            continue
        header, _, hunks = section.partition("\n@@")
        old = re.search(r"(?m)^--- (.+)$", header)
        new = re.search(r"(?m)^\+\+\+ (.+)$", header)
        renamed = re.search(r"(?m)^rename to (.+)$", header)
        renamed_from = re.search(r"(?m)^rename from (.+)$", header)
        fallback = re.search(r' b/(.+)$', header.splitlines()[0])
        token = renamed[1] if renamed else (new[1] if new and new[1] != "/dev/null" else (old[1] if old else None))
        if not token and fallback:
            token = "b/" + fallback[1]
        if not token:
            continue
        path = token if renamed else re.sub(r"^[ab]/", "", token.strip('"'))
        files.append({
            "path": path, "previous_path": renamed_from[1] if renamed_from else None,
            "status": "renamed" if renamed else (
                "added" if "new file mode " in header else ("removed" if "deleted file mode " in header else "modified")
            ),
            "additions": sum(line.startswith("+") for line in hunks.splitlines()),
            "deletions": sum(line.startswith("-") for line in hunks.splitlines()),
            "patch": "@@" + hunks if hunks else None,
        })
    if not files:
        raise ValueError("no parsed Git diff files")
    return files


def rest_pr(p):
    return {
        "number": p["number"], "github_pr_id": p["id"], "title": p["title"], "body": p.get("body"),
        "state": p["state"], "created_at": p.get("created_at"), "merged_at": p.get("merged_at"),
        "merge_sha": p.get("merge_commit_sha"), "base_branch": p["base"]["ref"], "head_branch": p["head"]["ref"],
        "head_sha": p["head"]["sha"], "url": p["html_url"],
    }


def rest_commit(c):
    return {
        "sha": c["sha"], "message": c["commit"]["message"], "url": c["html_url"],
        "authored_at": c["commit"]["author"]["date"], "committed_at": c["commit"]["committer"]["date"],
        "parents": [p["sha"] for p in c["parents"]],
        "timestamp_source": "REST Git committer timestamp",
    }


def rest_file(f):
    return {
        "path": f["filename"], "previous_path": f.get("previous_filename"), "status": f["status"],
        "additions": f["additions"], "deletions": f["deletions"], "patch": f.get("patch"),
    }


def rest_event(e):
    source = (e.get("source") or {}).get("issue") or {}
    return {
        "event": e["event"], "at": e.get("created_at"), "commit_sha": e.get("commit_id"),
        "source_url": source.get("html_url"), "source_number": source.get("number"),
    }
