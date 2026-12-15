"""Freeze a reproducible English OpenSpec cohort and retain prior grades."""

from hashlib import sha256
from pathlib import Path
import json
import re
import unicodedata

import duckdb

from common import ROOT, OUTPUTS, read_units, stable_spec_id, structural_features
from followup_fix_detection import write_csv, write_json
from rq1_mapping import read_csv
from score_specs import CRITERIA


KINDS = ("proposal.md", "design.md", "tasks.md")
REPO_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*/[A-Za-z0-9_][A-Za-z0-9_.-]*")
SECTIONS = re.compile(r"^===== (?:proposal|design|tasks)\.md \([^\r\n]+\) =====\r?$", re.M)
PRIOR_RUNS = (
    ("strict_batch_1", "no_thinking_approximate_human_calibrated_strict_rubric/spec_scores.csv"),
    ("strict_batch_2", "strict_rubric_batch2/spec_scores.csv"),
    ("calibrated", "no_thinking_approximate_human_calibrated/spec_scores.csv"),
    ("original", "no_thinking_approximate/spec_scores.csv"),
)
MAX_BUNDLE_CHARS = 100_000


def accepted_grade(row):
    return row.get("processing_status") in {"success", "cached"} and all(
        str(row.get(f"{criterion}_score")) in {"1", "2", "3", "4", "5"} for criterion in CRITERIA
    )


def prior_units():
    return {row["spec_id"]: row for name in ("spec_units.jsonl", "spec_units_batch2.jsonl")
            for row in read_units(OUTPUTS / name) if row["spec_id"]}


def clean_prose(text):
    text = re.sub(r"(?ms)^\s{0,3}(`{3,}|~{3,})[^\n]*\n.*?(?:^\s{0,3}\1[ \t]*$|\Z)", " ", text)
    text = re.sub(r"(?m)^ {4}[^\n]*", " ", text)
    text = re.sub(r"`[^`\n]+`|<!--.*?-->|https?://[^\s)>]+", " ", text, flags=re.S)
    return re.sub(r"\]\([^\n)]*\)|[<][^>\n]+[>]", " ", text)


def language_screen(documents, detector, english):
    scores = []
    for name, text in zip(KINDS, documents, strict=True):
        prose = clean_prose(text)
        words = re.findall(r"[^\W\d_]+(?:['’][^\W\d_]+)?", prose, re.UNICODE)
        if len(words) < 20:
            return None, f"{name}: insufficient prose for English screening"
        if sum(c.isalpha() and "LATIN" not in unicodedata.name(c, "") for c in prose) >= 3:
            return None, f"{name}: non-Latin prose"
        confidence = detector.compute_language_confidence_values(" ".join(words))
        if not confidence or confidence[0].language != english or confidence[0].value < 0.80:
            return None, f"{name}: English confidence below the inclusion threshold"
        for start in range(0, len(words), 80):
            chunk = words[start:start + 80]
            if len(chunk) >= 20:
                rank = detector.compute_language_confidence_values(" ".join(chunk))
                if rank and rank[0].language != english and rank[0].value >= 0.75:
                    return None, f"{name}: possible mixed-language prose"
        scores.append(round(confidence[0].value, 4))
    return scores, ""


def release_units():
    with duckdb.connect() as db:
        cursor = db.execute("""
            WITH artifacts AS (
              SELECT repo_name, regexp_replace(file_path, '/[^/]+$', '') AS change_dir,
                     kind, file_path, content, content_sha, fetch_status
              FROM read_parquet(?) WHERE kind IN ('proposal.md','design.md','tasks.md')
            ), bundles AS (
              SELECT repo_name, change_dir,
                     list(file_path ORDER BY kind DESC) AS paths,
                     list(content ORDER BY kind DESC) AS content,
                     list(content_sha ORDER BY kind DESC) AS shas
              FROM artifacts
              WHERE starts_with(change_dir, 'openspec/changes/') OR starts_with(change_dir, 'openspec/archive/')
              GROUP BY repo_name, change_dir
              HAVING count(*) = 3 AND count(DISTINCT kind) = 3
                 AND count(*) FILTER (WHERE fetch_status = 'done'
                     AND length(trim(content)) > 0 AND length(content_sha) > 0) = 3
                 AND sum(length(content)) <= ?
            )
            SELECT * FROM bundles
            ORDER BY sha256(repo_name || ':' || change_dir), repo_name, change_dir
        """, [str(ROOT / "data/openspec_artifact_files.parquet"), MAX_BUNDLE_CHARS])
        while records := cursor.fetchmany(128):
            for repo, change_dir, paths, documents, shas in records:
                # Sort by role explicitly so the text hash matches the existing grader.
                by_role = {Path(path).name: (path, text, digest)
                           for path, text, digest in zip(paths, documents, shas, strict=True)}
                if set(by_role) != set(KINDS):
                    continue
                paths, documents, shas = map(list, zip(*(by_role[k] for k in KINDS), strict=True))
                text = "\n\n".join(f"===== {kind} ({path}) =====\n\n{body.strip()}"
                                   for kind, path, body in zip(KINDS, paths, documents, strict=True)) + "\n"
                yield {
                    "spec_id": stable_spec_id(repo, change_dir), "repo_name": repo, "change_dir": change_dir,
                    "source_paths": paths, "artifact_content_shas": shas, "text": text,
                    "document_hash": sha256(text.encode()).hexdigest(), **structural_features(text),
                }


def bundle_status(unit, detector, english):
    repo, directory, text = (unit[key] for key in ("repo_name", "change_dir", "text"))
    if not REPO_NAME.fullmatch(repo) or any(part in {".", ".."} for part in repo.split("/")):
        return None, "invalid GitHub repository name"
    paths = [f"{directory}/{kind}" for kind in KINDS]
    if (not directory.startswith(("openspec/changes/", "openspec/archive/")) or unit["source_paths"] != paths
            or len(unit["artifact_content_shas"]) != 3 or not all(unit["artifact_content_shas"])
            or len(text) > MAX_BUNDLE_CHARS or sha256(text.encode()).hexdigest() != unit["document_hash"]
            or stable_spec_id(repo, directory) != unit["spec_id"]):
        return None, "invalid, changed or oversized specification bundle"
    documents = SECTIONS.split(text)[1:]
    if len(documents) != 3:
        return None, "expected one proposal, design and task document"
    return language_screen(documents, detector, english)


def cohort_key(unit):
    directory = unit["change_dir"].replace("openspec/archive/", "openspec/changes/archive/", 1)
    directory = re.sub(r"/archive/(?:\d{4}-\d{2}-\d{2}-)?", "/", directory)
    return unit["repo_name"].casefold(), directory


def prepare(run, count, cutoff):
    try:
        from lingua import Language, LanguageDetectorBuilder
    except ImportError as error:
        raise ValueError("Install requirements-final-pass.txt before preparing the cohort") from error
    detector = LanguageDetectorBuilder.from_all_languages().with_low_accuracy_mode().build()
    prior = prior_units()
    ordered = sorted(prior.values(), key=lambda row: (row["repo_name"].casefold(), row["change_dir"]))
    chosen, decisions, seen = [], [], set()

    def select(unit, scores, source):
        seen.add(cohort_key(unit))
        chosen.append({**unit, "selection_source": source, "english_confidence_by_document": scores})

    for unit in ordered:
        scores, reason = bundle_status(unit, detector, Language.ENGLISH)
        key = cohort_key(unit)
        if not reason and key in seen:
            reason = "duplicate of an included package"
        if not reason and len(chosen) == count:
            reason = "smoke-test cohort size reached"
        if not reason:
            select(unit, scores, "prior")
        decisions.append({k: unit[k] for k in ("spec_id", "repo_name", "change_dir", "document_hash")} |
                         {"included": not reason, "reason": reason, "english_confidence_by_document": scores})

    scanned = 0
    if len(chosen) < count:
        for unit in release_units():
            scanned += 1
            if unit["spec_id"] in prior or cohort_key(unit) in seen:
                continue
            scores, reason = bundle_status(unit, detector, Language.ENGLISH)
            if not reason:
                select(unit, scores, "release")
                if len(chosen) % 100 == 0:
                    print(f"Selected {len(chosen)}/{count} English packages", flush=True)
                if len(chosen) == count:
                    break
    write_csv(run / "previous_spec_selection.csv", decisions)
    if len(chosen) != count:
        raise ValueError(f"Found {len(chosen)} eligible packages; requested {count}")
    frozen = {"count": count, "audit_cutoff_utc": cutoff, "source_packages_examined": scanned, "units": chosen}
    write_json(run / "cohort.json", frozen)
    print(f"Frozen cohort: {len(chosen)} packages, {sum(u['selection_source'] == 'prior' for u in chosen)} from earlier work", flush=True)
    return frozen


def reusable_grades(units):
    selected = {row["spec_id"]: row["document_hash"] for row in units}
    history, strict = [], {}
    for label, relative in PRIOR_RUNS:
        for row in read_csv(OUTPUTS / relative):
            included = row["spec_id"] in selected
            exact = included and selected[row["spec_id"]] == row["document_hash"]
            history.append({**row, "prior_run": label, "selected_for_final_pass": included,
                            "matches_selected_text": exact})
            if exact and label.startswith("strict_") and accepted_grade(row):
                strict[row["spec_id"]] = {**row, "grade_status": "reused_strict_grade"}
    return strict, history
