#!/usr/bin/env python3
"""Rebuild the SpecMine report results from the saved scoring and review ledgers."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from collections import Counter
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from statistics import mean, median

import numpy as np

from plot_followups import plot_followups

ROOT = Path(__file__).resolve().parent
OUTPUTS = ROOT / "outputs"
METRICS = ("clarity", "specificity", "traceability", "tests")
METRIC_LABELS = ("Clarity", "Specificity", "Traceability", "Testability")
SCORING_RUNS = (
    ("Original rubric, Batch 1", "no_thinking_approximate"),
    ("Original rubric with human examples, Batch 1", "no_thinking_approximate_human_calibrated"),
    ("Strict rubric with human examples, Batch 1", "no_thinking_approximate_human_calibrated_strict_rubric"),
    ("Strict rubric with human examples, Batch 2", "strict_rubric_batch2"),
)
CATEGORY_LABELS = {
    "verified_fix": "Verified fix",
    "candidate_only": "Unverified fix candidate",
    "complete_zero": "Complete window, zero fixes",
    "screen_no_signal": "Screened, no qualifying signal",
    "no_usable_link": "No usable implementation link",
}
POSITIVE = {"verified_fix", "candidate_only"}
NEGATIVE = {"complete_zero", "screen_no_signal"}
DISPLAY_NAMES = {
    "Phunguy65/zero-meeting-system": "Zero Meeting System",
    "podlodka-ai-club/the-furnace": "The Furnace",
    "Benni-Math/ormstunga": "Ormstunga",
    "microsoft-sgp/m365copilot-game": "M365 Copilot Game",
    "Bochner/lazyssh": "LazySSH",
    "Niord/bluetti_connector": "Bluetti Connector",
    "LisandroRomero/sdd-parcial1-gestion": "SDD Parcial 1 (backend)",
    "yasdef/yasdef-overmind": "Overmind",
    "WENZIZZHENG/story-spec": "Story Spec",
    "finol-digital/Card-Game-Simulator": "Card Game Simulator",
    "crsmithdev/edm": "EDM",
    "leike0813/Zotero-Skills": "Zotero Skills",
    "qzw881130/AI-NovelFlow": "AI-NovelFlow",
    "typemd/typemd": "TypeMD",
    "BlackBeltTechnology/pi-agent-dashboard": "Pi Agent Dashboard",
    "Kahtaf/OpenCandle": "OpenCandle",
    "open-platform-model/opm-operator": "OPM Operator",
    "szzzzzz111/agentic-codeops": "Agentic CodeOps",
    "cominotti/lushtext": "Lushtext",
    "aditrioka/nearyou-id": "NearYou",
    "Acerola-1/hagimi-monitor": "Hagimi Monitor",
    "codeurjc/codeurjc-slidev": "Slidev",
}
EARLY_DISPLAY_ORDER = list(DISPLAY_NAMES)[:11]
csv.field_size_limit(10_000_000)


def load_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_csv(path, rows):
    if not rows:
        raise ValueError(f"No rows to write to {path}")
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def flag(field):
    return str(field).strip().lower() in {"1", "true", "yes"}


def number(row, key):
    return int(row[key] or 0)


def spec_mean(row):
    return sum(Decimal(row[f"{name}_score"]) for name in METRICS) / 4


def require(actual, expected, label):
    if actual != expected:
        raise ValueError(f"{label} did not match the frozen report: {actual!r} vs {expected!r}")


def verify_inputs():
    for record in load_json(ROOT / "frozen/input_manifest.json"):
        path = ROOT / record["path"]
        with path.open("rb") as handle:
            actual = hashlib.file_digest(handle, "sha256").hexdigest()
        require(actual, record["sha256"], record["path"])


def grading_tables(dest):
    accepted = []
    table1 = []
    for label, folder in SCORING_RUNS:
        rows = load_csv(OUTPUTS / folder / "spec_scores.csv")
        good = [r for r in rows if r["processing_status"] in {"success", "cached"}]
        grades = [spec_mean(r) for r in good]
        if any(not 1 <= int(r[f"{m}_score"]) <= 5 for r in good for m in METRICS):
            raise ValueError(f"Invalid accepted rating in {folder}")
        accepted.append({r["spec_id"]: r for r in good})
        table1.append({
            "configuration": label, "accepted": len(good), "attempted": len(rows),
            "mean_grade": f"{mean(grades):.2f}", "perfect": grades.count(5),
            "flagged": sum(flag(r["requires_evidence_review"]) for r in good),
        })
    table2 = []
    for metric, title in zip(METRICS, METRIC_LABELS, strict=True):
        first, second = ([int(r[f"{metric}_score"]) for r in run.values()] for run in accepted[2:])
        table2.append({
            "criterion": title, "batch_1_mean": f"{mean(first):.2f}", "batch_2_mean": f"{mean(second):.2f}",
            "batch_1_at_5": f"{first.count(5)}/{len(first)}", "batch_2_at_5": f"{second.count(5)}/{len(second)}",
        })
    paired = {}
    for name, older, newer in (
        ("human_calibration", accepted[0], accepted[1]),
        ("strict_rubric", accepted[1], accepted[2]),
    ):
        pairs = [(spec_mean(older[k]), spec_mean(newer[k])) for k in sorted(older.keys() & newer.keys())]
        paired[name] = {
            "packages": len(pairs), "earlier_mean": round(float(mean(a for a, b in pairs)), 2),
            "later_mean": round(float(mean(b for a, b in pairs)), 2),
            "declined": sum(a > b for a, b in pairs), "improved": sum(a < b for a, b in pairs),
            "unchanged": sum(a == b for a, b in pairs),
        }
    write_csv(dest / "table_1_grading.csv", table1)
    write_csv(dest / "table_2_rubric_dimensions.csv", table2)
    require([list(r.values())[1:] for r in table1],
            [[47, 50, "4.71", 23, 33], [46, 50, "4.67", 24, 36], [44, 50, "4.52", 21, 39], [36, 50, "4.59", 15, 29]],
            "Table 1")
    require([list(r.values())[1:] for r in table2],
            [["4.68", "4.92", "34/44", "33/36"], ["4.55", "4.64", "31/44", "25/36"],
             ["4.82", "4.92", "38/44", "33/36"], ["4.05", "3.89", "21/44", "16/36"]],
            "Table 2")
    return {"rubric_comparisons": paired, "strict_accepted": sum(len(r) for r in accepted[2:]),
            "strict_perfect": sum(r["perfect"] for r in table1[2:]),
            "strict_flagged": sum(r["flagged"] for r in table1[2:])}


def november_tables(dest):
    api = load_json(OUTPUTS / "followup_fix_detection_2026-11-16/run_metrics.json")
    clones = load_csv(OUTPUTS / "rq1_clone_review_2026-11-16/per_specification_results.csv")
    cached = OUTPUTS / "followup_cached_2026-11-16"
    status = load_csv(cached / "spec_status.csv")
    candidates = load_csv(cached / "followup_candidates.csv")
    by_spec = {row["spec_id"]: row for row in status}
    verified = [row for row in candidates if row["review_status"] == "confirmed"]
    table3 = [
        {"collection_pass": "GitHub metadata and public pages", "validated_links": api["mapping"]["validated"],
         "verified_fixes": api["candidate_classifications"]["confirmed"], "complete_counts": api["verified_full_window_counts"]},
        {"collection_pass": "Temporary clones and targeted review", "validated_links": sum(bool(r["implementation_sha"]) for r in clones),
         "verified_fixes": sum(number(r, "verified_fix_count_lower_bound") for r in clones),
         "complete_counts": sum(bool(r["full_window_fix_count"]) for r in clones)},
        {"collection_pass": "Cached Git scan and independent review", "validated_links": sum(bool(r["implementation_landed_sha"]) for r in status),
         "verified_fixes": len(verified), "complete_counts": sum(bool(r["full_window_fix_count"]) for r in status)},
    ]
    require([list(r.values())[1:] for r in table3], [[19, 1, 0], [19, 3, 0], [28, 9, 0]], "Table 3")
    write_csv(dest / "table_3_collection_coverage.csv", table3)

    timing = Counter()
    evidence = []
    for candidate in candidates:
        spec = by_spec[candidate["spec_id"]]
        delta = datetime.fromisoformat(candidate["candidate_landed_at"]) - datetime.fromisoformat(spec["observation_start"])
        if not timedelta() < delta <= timedelta(days=180):
            raise ValueError(f"Candidate outside its observation window: {candidate['candidate_sha']}")
        bucket = "days_1_to_30" if delta <= timedelta(days=30) else (
            "days_31_to_90" if delta <= timedelta(days=90) else "days_91_to_180"
        )
        timing[bucket, candidate["review_status"]] += 1
        if candidate["review_status"] == "confirmed":
            base = f"https://github.com/{spec['repo_name']}"
            identity = candidate["verified_fix_identity"]
            kind, fix = identity.split(":", 1)
            evidence.append({
                "project": DISPLAY_NAMES.get(spec["repo_name"], spec["repo_name"]),
                "spec_id": spec["spec_id"], "fix_identity": identity,
                "days_since_landing": round(delta.total_seconds() / 86400, 2),
                "original_change": f"{base}/commit/{spec['implementation_landed_sha']}",
                "fix": f"{base}/{'pull' if kind == 'pr' else 'commit'}/{fix}",
                "verification_method": candidate["verification_method"],
                "further_evidence": candidate["evidence_urls"],
            })
    notes = load_csv(ROOT / "frozen/first_nine_review_notes.csv")
    by_project = {r["project"]: r for r in evidence}
    require(set(by_project), {n["project"] for n in notes}, "Evidence appendix projects")
    evidence = [by_project[n["project"]] | n for n in notes]
    require(len({r["spec_id"] for r in evidence}), 9, "Table 8 verified specifications")
    write_csv(dest / "table_8_verified_fix_evidence.csv", evidence)
    buckets = [
        {"window": label, "candidate_records": sum(n for (bucket, _), n in timing.items() if bucket == label),
         "reviewed": sum(n for (bucket, state), n in timing.items() if bucket == label and state != "needs_review"),
         "confirmed": timing[label, "confirmed"], "unrelated": timing[label, "unrelated"],
         "ambiguous": timing[label, "ambiguous"], "needs_review": timing[label, "needs_review"]}
        for label in ("days_1_to_30", "days_31_to_90", "days_91_to_180")
    ]
    require([(r["candidate_records"], r["reviewed"], r["confirmed"]) for r in buckets],
            [(665, 46, 7), (601, 11, 1), (589, 7, 1)], "November verification timing")
    write_csv(dest / "november_fix_timing.csv", buckets)
    return {"november_candidate_status": dict(Counter(r["review_status"] for r in candidates)),
            "november_elapsed_spec_windows": sum(flag(r["window_elapsed_at_cutoff"]) for r in status),
            "november_verified_fix_identities": dict(Counter(r["fix_identity"].split(":")[0] for r in evidence)),
            "api_merged_pr_records": api["inventory_prs"], "api_pr_records_with_paths": api["pr_rows_with_retrieved_paths"],
            "clone_screened_candidates": sum(number(r, "screened_candidates") for r in clones)}


def dec_tables(dest):
    continuation = OUTPUTS / "followup_continuation_2026-12-11"
    fixed = OUTPUTS / "followup_fixed_order_2026-12-11"
    early = {r["repo_name"]: r for r in load_csv(continuation / "completed_windows.csv")}
    table4 = []
    for repo in EARLY_DISPLAY_ORDER:
        r = early[repo]
        table4.append({
            "implementation": DISPLAY_NAMES[repo], "landings": number(r, "first_parent_integrations"),
            "merged_prs": number(r, "github_merged_prs"), "fixes": number(r, "full_window_fix_count"),
            "mean_grade": f"{Decimal(r['mean_grade']):.2f}",
            "scored_text_matches_landing": flag(r["scored_text_matches_landing"]),
        })
    windows = sorted(load_csv(fixed / "window_audit.csv"), key=lambda r: int(r["fixed_order"]))
    table5 = [
        {"order": int(r["fixed_order"]), "implementation": DISPLAY_NAMES[r["repo_name"]],
         "fixes": number(r, "full_window_fix_count"), "mean_landing_grade": f"{Decimal(r['mean_landing_grade']):.2f}"}
        for r in windows
    ]
    write_csv(dest / "table_4_initial_windows.csv", table4)
    write_csv(dest / "table_5_fixed_order_windows.csv", table5)
    require((len(table4), sum(r["fixes"] for r in table4)), (11, 6), "Table 4")
    require((len(table5), sum(r["fixes"] for r in table5)), (10, 7), "Table 5")
    paired = load_csv(fixed / "paired_results.csv")
    matching = [r for r in paired if flag(r["original_version_matches"]) and r["original_grade"]]

    def ratio(rows, grade, ceiling):
        group = [r for r in rows if (Decimal(r[grade]) == 5) == ceiling]
        return f"{sum(number(r, 'full_window_fix_count') > 0 for r in group)}/{len(group)}"

    table6 = [{"basis": name, "grade_5": ratio(rows, grade, True), "below_5": ratio(rows, grade, False)}
              for name, rows, grade in (
                  ("Separate AI grade on landing text, all 21 cases", paired, "landing_grade"),
                  ("Original grade, 18 matching cases", matching, "original_grade"),
                  ("Separate AI grade, same 18 cases", matching, "landing_grade"),
              )]
    require([(r["grade_5"], r["below_5"]) for r in table6], [("2/7", "9/14"), ("5/11", "5/7"), ("2/6", "8/12")], "Table 6")
    write_csv(dest / "table_6_landing_grade_comparison.csv", table6)
    matches = {r["spec_id"] for r in matching}
    ratings = [r for r in load_csv(fixed / "landing_grade_review.csv") if r["spec_id"] in matches]
    agreements = {key: sum(r[key] == r[f"original_{key}"] for r in ratings) for key in METRICS}
    require(sum(agreements.values()), 54, "Same-text grade agreements")
    return {
        "initial_windows": len(table4), "initial_matching_text": sum(r["scored_text_matches_landing"] for r in table4),
        "new_first_parent_landings": sum(number(r, "first_parent_landings") for r in windows),
        "new_merged_prs": sum(number(r, "github_target_prs") for r in windows),
        "nested_prs_reconciled": sum(number(r, "nested_prs") for r in windows),
        "separately_reviewed_historical_prs": sum(number(r, "historical_prs_separately_reviewed") for r in windows),
        "completed_windows_with_fix": sum(number(r, "full_window_fix_count") > 0 for r in paired),
        "fixes_in_completed_windows": sum(number(r, "full_window_fix_count") for r in paired),
        "all_four_grades_agree": sum(all(r[k] == r[f"original_{k}"] for k in METRICS) for r in ratings),
        "criterion_agreements": agreements,
        "final_original_cohort_verified_lower_bound": load_json(fixed / "comparison_summary.json")["total_cohort_verified_fix_lower_bound"],
    }


def review_table(dest):
    rows = load_csv(OUTPUTS / "rq2_review_coverage_2026-12-15.csv")
    validated = [r for r in rows if r["sample"] == "validated_implementation"]
    pilot = [r for r in rows if r["sample"] == "purposive_pilot"]
    table7 = [
        ("Validated implementation PRs checked", len(validated)),
        ("PRs with at least one submitted review", sum(number(r, "reviews_submitted") > 0 for r in validated)),
        ("Submitted reviews", sum(number(r, "reviews_submitted") for r in validated)),
        ("PRs with at least one inline thread", sum(number(r, "inline_threads") > 0 for r in validated)),
        ("Inline threads on any PR file", sum(number(r, "inline_threads") for r in validated)),
        ("Inline threads on the focal specification", sum(number(r, "matched_spec_threads") for r in validated)),
        ("Inline threads on focal implementation code or tests", sum(number(r, "matched_code_threads") for r in validated)),
        ("PRs with inline threads on both focal artifacts", sum(bool(number(r, "matched_spec_threads") and number(r, "matched_code_threads")) for r in validated)),
    ]
    require([n for label, n in table7], [11, 4, 18, 2, 6, 0, 1, 0], "Table 7")
    write_csv(dest / "table_7_review_coverage.csv", [{"measure": label, "count": n} for label, n in table7])
    return {"pilot_prs": len(pilot), "pilot_inline_threads": sum(number(r, "inline_threads") for r in pilot),
            "pilot_spec_threads": sum(number(r, "spec_threads") for r in pilot),
            "pilot_code_threads": sum(number(r, "code_or_test_threads") for r in pilot),
            "pilot_other_threads": sum(number(r, "other_threads") for r in pilot),
            "pilot_nonautomated_spec_threads": sum(number(r, "matched_nonautomated_spec_threads") for r in pilot),
            "pilot_nonautomated_code_threads": sum(number(r, "matched_nonautomated_code_threads") for r in pilot)}


def ranks(values):
    _, inverse, counts = np.unique(values, return_inverse=True, return_counts=True)
    return (np.cumsum(counts) - (counts - 1) / 2)[inverse]


def centered_unit_columns(x):
    x = x - x.mean(axis=0)
    return x / np.linalg.norm(x, axis=0)


def correlations(specs, outcomes):
    labels = list(outcomes)
    matrix = np.array([[float(specs[sid][key]) for key in ("mean_grade", *(f"{m}_score" for m in METRICS))]
                       for sid in labels])
    y = np.array([outcomes[sid] in POSITIVE for sid in labels])
    x = centered_unit_columns(np.column_stack([ranks(column) for column in matrix.T]))
    y = centered_unit_columns(ranks(y))
    observed = y @ x
    repeats = 99_999
    rng = np.random.default_rng(20261215)
    at_least = np.zeros(x.shape[1], dtype=int)
    for start in range(0, repeats, 1024):
        n = min(1024, repeats - start)
        permuted = rng.permuted(np.broadcast_to(y, (n, len(y))), axis=1)
        at_least += (np.abs(permuted @ x) >= np.abs(observed) - 1e-12).sum(axis=0)
    probabilities = (at_least + 1) / (repeats + 1)
    return [{"predictor": label, "included_specs": len(labels), "spearman_rho": f"{coef:.6f}", "p_value": f"{p:.5f}"}
            for label, coef, p in zip(("Overall grade", *METRIC_LABELS), observed, probabilities, strict=True)]


def report_grade_tables(specs, dest):
    rubric_rows = []
    for metric, label in zip(METRICS, METRIC_LABELS, strict=True):
        scores = [int(Decimal(row[f"{metric}_score"])) for row in specs.values()]
        counts = Counter(scores)
        rubric_rows.append({"category": label, **{f"score_{n}": counts[n] for n in range(1, 6)},
                            "mean": f"{mean(scores):.3f}"})
    write_csv(dest / "report_rubric_distribution.csv", rubric_rows)

    graded, with_fix, fixes = Counter(), Counter(), Counter()
    for row in specs.values():
        grade = spec_mean(row)
        require(grade, Decimal(row["mean_grade"]), f"Mean grade for {row['spec_id']}")
        repairs = set(json.loads(row["verified_fix_ids"] or "[]"))
        require(len(repairs), number(row, "verified_fixes_found"), f"Verified repairs for {row['spec_id']}")
        graded[grade] += 1
        with_fix[grade] += bool(repairs)
        fixes[grade] += len(repairs)

    grades = [Decimal(quarter) / 4 for quarter in range(20, 5, -1)]
    table = [{"grade": f"{grade:.2f}", "graded_specs": graded[grade],
              "specs_with_verified_fix": with_fix[grade], "verified_fixes": fixes[grade]} for grade in grades]
    total_graded = sum(graded.values())
    total_with_fix = sum(with_fix.values())
    total_fixes = sum(fixes.values())
    require(sum(row["graded_specs"] for row in table), total_graded, "Grades in report table")
    require((total_graded, total_with_fix, total_fixes), (500, 9, 12), "Report grade and repair totals")
    totals = {"grade": "Total", "graded_specs": total_graded,
              "specs_with_verified_fix": total_with_fix, "verified_fixes": total_fixes}
    write_csv(dest / "report_verified_fixes_by_grade.csv", [*table, totals])
    return {"overall_mean_grade": float(mean(graded.elements())), "verified_repairs": total_fixes}


def final_scan(dest):
    path = OUTPUTS / "final_pass_1000/parallel_followups"
    specs = {r["spec_id"]: r for r in load_csv(path / "spec_status.csv")
             if r["grade_status"] in {"graded", "reused_strict_grade"}}
    report = report_grade_tables(specs, dest)
    hits = Counter()
    candidates = load_csv(path / "followup_candidates.csv")
    for c in candidates:
        sid = c["spec_id"]
        if sid not in specs or c["implementation_sha"] != specs[sid]["implementation_sha"]:
            continue
        if c["review_status"] in {"confirmed", "unrelated"} or c["manual_decision"] in {"confirmed", "unrelated"}:
            continue
        if c["verified_fix_identity"]:
            continue
        if flag(c["corrective_signal"]) and (json.loads(c["focal_path_overlap"] or "[]") or flag(c["original_implementation_reference"])):
            hits[sid] += 1
    outcomes = {}
    for sid, row in specs.items():
        if number(row, "verified_fixes_found"):
            label = "verified_fix"
        elif row["full_180_day_fix_count"] == "0":
            label = "complete_zero"
        elif hits[sid]:
            label = "candidate_only"
        elif row["implementation_sha"] and row["observed_through"]:
            label = "screen_no_signal"
        else:
            label = "no_usable_link"
        outcomes[sid] = label
    counts = Counter(outcomes.values())
    require(dict(counts), {"verified_fix": 9, "candidate_only": 145, "complete_zero": 9,
                           "screen_no_signal": 64, "no_usable_link": 273}, "Figure outcome groups")
    reference_chart = load_csv(OUTPUTS / "graphs/spec_grades_and_followup_fixes_preliminary.csv")
    require(outcomes, {r["spec_id"]: r["preliminary_outcome"] for r in reference_chart}, "Figure per-spec classifications")
    # Keep the published row ordering for deterministic Monte Carlo p-values.
    eligible = {r["spec_id"]: outcomes[r["spec_id"]] for r in reference_chart
                if outcomes[r["spec_id"]] in POSITIVE | NEGATIVE}
    rho = correlations(specs, eligible)
    require([round(float(r["spearman_rho"]), 3) for r in rho],
            [0.017, -0.037, 0.028, -0.024, 0.011], "Spearman coefficients")
    require([round(float(r["p_value"]), 3) for r in rho],
            [0.797, 0.699, 0.685, 0.694, 0.872], "Spearman p-values")
    write_csv(dest / "spearman.csv", rho)
    grades = sorted({Decimal(r["mean_grade"]) for r in specs.values()}, reverse=True)
    grouped = Counter((Decimal(specs[sid]["mean_grade"]), state) for sid, state in outcomes.items())
    series = [{"grade": f"{grade:.2f}", **{k: grouped[grade, k] for k in CATEGORY_LABELS}} for grade in grades]
    write_csv(dest / "figure_grade_outcomes.csv", series)
    write_csv(dest / "figure_spec_outcomes.csv", [
        {"spec_id": row["spec_id"], "repo_name": row["repo_name"], "mean_grade": row["mean_saved_grade"],
         "outcome": outcomes[row["spec_id"]], "qualifying_candidate_count": hits[row["spec_id"]]}
        for row in reference_chart
    ])
    inferred = sum(state == "candidate_only" and specs[sid]["implementation_status"] == "inferred"
                   for sid, state in outcomes.items())
    plot_followups(series, dest / "figure_grades_and_followup", inferred)
    return {**report, "n_graded": len(specs), "candidate_records": len(candidates),
            "specs_with_any_candidate": len({r["spec_id"] for r in candidates}),
            "outcomes": dict(counts), "candidate_only_inferred": inferred,
            "class_1": sum(state in POSITIVE for state in eligible.values()),
            "class_0": sum(state in NEGATIVE for state in eligible.values())}


def supplementary():
    clone = OUTPUTS / "rq1_clone_review_2026-11-16"
    benchmark = load_csv(OUTPUTS / "rq1_clone_benchmark_2026-11-16/clone_benchmark.csv")
    events = [json.loads(line) for line in (clone / "model_reviews.jsonl").read_text(encoding="utf-8").splitlines()]
    controls = [r for r in events if r["gold_label"]]
    gold = [r for r in controls if r["gold_label"] == "confirmed"]
    pilots = load_csv(ROOT / "research/rq1_followup_verification/per_specification_results.csv")
    scope = load_json(clone / "retrieval_scope_check.json")
    third = load_csv(OUTPUTS / "followup_continuation_2026-12-11/batch_03_independent_review.csv")
    candidates = load_csv(OUTPUTS / "followup_cached_2026-11-16/presentation_triage_25.csv")
    disposition = {(r["spec_id"], r["candidate_sha"]): r["review_status"]
                   for r in load_csv(OUTPUTS / "followup_cached_2026-11-16/followup_candidates.csv")}
    return {
        "later_model_cases": len(candidates),
        "later_model_raw_positive": sum(r["label"] == "confirmed" for r in candidates),
        "later_model_quote_checked_positive": sum(r["proposal"] == "confirmed" for r in candidates),
        "later_model_raw_positives_independently_confirmed": sum(
            r["label"] == "confirmed" and disposition[r["spec_id"], r["candidate_sha"]] == "confirmed" for r in candidates
        ),
        "benchmark_cases": len(benchmark), "benchmark_median_seconds": round(median(float(r["total_seconds"]) for r in benchmark), 2),
        "model_candidates": len(events), "model_median_seconds": round(median(float(r["seconds"]) for r in events), 2),
        "model_gold_controls": len(controls), "known_fixes_in_controls": len(gold),
        "raw_true_proposals": sum(r["label"] == "confirmed" for r in gold),
        "raw_other_proposals": sum(r["label"] == "confirmed" and r["gold_label"] != "confirmed" for r in controls),
        "quote_checked_true_proposals": sum(r["proposal"] == "confirmed" for r in gold),
        "known_fixes_retrieved_original_scope": sum(r["gold_retrieved"].get("confirmed", 0) for r in scope if r["method"] == "original scope"),
        "known_fixes_retrieved_expanded_scope": sum(r["gold_retrieved"].get("confirmed", 0) for r in scope if r["method"] != "original scope"),
        "pilot_verified_fixes": sum(number(r, "confirmed_fix_count") for r in pilots),
        "pilot_unrelated": sum(number(r, "unrelated_candidate_count") for r in pilots),
        "pilot_ambiguous": sum(number(r, "ambiguous_candidate_count") for r in pilots),
        "pilot_complete_zeros": sum(r["full_window_confirmed_fix_count"] == "0" for r in pilots),
        "dec_11_57_candidate_review": dict(Counter(r["independent_classification"] for r in third)),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "reproduced")
    args = parser.parse_args()
    verify_inputs()
    dest = args.output.resolve()
    dest.mkdir(parents=True, exist_ok=True)
    summary = {"grading": grading_tables(dest), "november": november_tables(dest),
               "december": dec_tables(dest), "review_feedback": review_table(dest),
               "final_scan": final_scan(dest), "supplementary": supplementary()}
    (dest / "report_results.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"Rebuilt the report tables, presentation figure, and supporting analyses in {dest}")


if __name__ == "__main__":
    main()

