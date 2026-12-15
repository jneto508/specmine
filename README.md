# SpecMine replication package

CS 520, Fall 2026 · Declan Daley, Joshua Neto, and Alexandre Banos

This repository supports the final report, **Spec Quality and Follow-Up Fixes in SpecMine**, and the grade-versus-follow-up chart from the presentation. It contains the collection and grading scripts, the rubric, saved grades and review decisions, and the report source and PDF.

## Replay the submitted results

Use Python 3.11 and open a terminal in this repository.

**Windows PowerShell**

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-replication.txt
.\.venv\Scripts\python.exe -B reproduce.py
```

**macOS or Linux**

```sh
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements-replication.txt
.venv/bin/python -B reproduce.py
```

The replay checks the bundled input hashes first. After dependency installation, it runs without Ollama, GitHub, or the full dataset download. The default output is `reproduced/`. Use `--output PATH` to write somewhere else.

| Report or presentation result | File generated in reproduced/ | Saved input |
|---|---|---|
| Table 1. Rubric score distribution | `report_rubric_distribution.csv` | Four rubric scores for each of the 500 accepted grades in `spec_status.csv` |
| Table 2. Verified follow-up fixes by grade | `report_verified_fixes_by_grade.csv` | Overall grades and distinct verified repair IDs in `spec_status.csv` |
| Table 3. Spearman correlations | `spearman.csv` | Grades and binary outcomes rebuilt from the screening ledgers |
| Review coverage for RQ2 | `table_7_review_coverage.csv` | PR-by-PR review counts in `rq2_review_coverage_2026-12-15.csv` |
| Timing of the first nine verified repairs | `november_fix_timing.csv` | Candidate dates and review decisions from the earlier audit |
| Overall mean grade and outcome totals | `report_results.json` under `final_scan` | Accepted grades and screening ledgers |
| 500-spec presentation figure | `figure_grades_and_followup.png`, its PDF, and the chart CSVs | Saved grades and screening ledgers |

The source of the report is `outputs/SpecMine_Final_Report.tex`. Use `tectonic outputs/SpecMine_Final_Report.tex` to build it, or open the included PDF. To check either worked example, look up TypeMD or LazySSH in `outputs/rq1_clone_review_2026-11-16/independent_adjudications.json`. The replay also rebuilds supporting CSVs for the earlier grading and 180-day window audits.

### How we counted cases

- Grades use the average of four integer rubric scores. The 500 accepted grades include 57 reused grades on identical spec text and 443 specs graded in the final pass.
- The larger scan uses a file overlap or a reference to the implementation along with corrective language. We leave out candidates the reviewer ruled unrelated. We count a zero only after a complete review of the 180-day window.
- The rank correlation uses 227 specs. The positive group has 9 specs with a verified fix and 145 with an unverified candidate. The other group has 9 completed windows with zero fixes and 64 screens with no qualifying signal. We exclude 273 specs without a usable link. The code uses average ranks for ties and 99,999 two-sided permutations with seed 20261215.
- Each inline thread is counted once using its opening comment. The review coverage table uses the 11 validated implementation PRs. The five-PR purposive pilot has its own label.
- For a verified fix, the original patch must show what the spec introduced and the later patch must show the repair. Nine graded specs had a verified fix, with 12 distinct repairs in total. The verified-fix table counts recorded repairs at each grade, including rows where verified counts are zero and search coverage varies by spec.

## Get the full release and audit the input counts

Our raw input was the July 2026 SpecMine v1.0 Parquet release. Follow the SpecMine download on the [MSR 2027 Mining Challenge page](https://2027.msrconf.org/track/msr-2027-mining-challenge), which points to [Zenodo DOI 10.5281/zenodo.22102779](https://doi.org/10.5281/zenodo.22102779). A course-provided copy of the same release works too. Extract the Parquet files into `data/` at the repository root, or pass their directory with `--data`. The exact file names, sizes, and hashes are in `frozen/release_manifest.json`. We use the Parquet exports. The MySQL, CSV, and JSONL downloads are optional. See `LICENSE-SPECMINE.txt` for dataset attribution and the release license.

The raw release audit needs `openspec_artifact_files.parquet`, `pr_files.parquet`, and `pull_requests.parquet`. With the virtual environment's Python, run:

```sh
python -B release_tools.py audit --data data --output reproduced/dataset_audit.json
```

This verifies the saved SHA-256 hashes and recomputes the release audit counts. The raw files are about 1.6 GB in total. The repo includes the derived scoring and review evidence needed for the quick replay. The saved Parquet audit is in `frozen/dataset_audit.json`.

To restore the exact grading text from the release, run:

```sh
python -B release_tools.py hydrate --data data
```

This reconstructs the two earlier 50-spec batches and the 1,000-spec frozen cohort using the saved file paths and artifact hashes. It verifies every reconstructed bundle against its original text hash. The restored file paths are `outputs/spec_units.jsonl`, `outputs/spec_units_batch2.jsonl`, and `outputs/live_final_pass/cohort.json`.

## Optional live runs

The main replay is for reproducing the submitted numbers. Live model responses, API limits, and repository histories can change. A new candidate still requires evidence review to become a verified fix.

For live grading, install `requirements-final-pass.txt` and run [Ollama](https://ollama.com/) locally. Then obtain the model with `ollama pull gemma4:12b`. After restoring the grading inputs, use these commands with the environment's Python. The scorer uses the saved rubric and calibration files.

```sh
python -B src/score_specs.py --input outputs/spec_units.jsonl --output-dir reproduced/live/original --model gemma4:12b --num-ctx 32768 --num-predict 3000 --no-thinking --evidence-mode approximate
python -B src/score_specs.py --input outputs/spec_units.jsonl --output-dir reproduced/live/calibrated --model gemma4:12b --num-ctx 32768 --num-predict 3000 --no-thinking --evidence-mode approximate --human-calibration
python -B src/score_specs.py --input outputs/spec_units.jsonl --output-dir reproduced/live/strict-b1 --model gemma4:12b --num-ctx 32768 --num-predict 3000 --no-thinking --evidence-mode approximate --human-calibration --strict-rubric
python -B src/score_specs.py --input outputs/spec_units_batch2.jsonl --output-dir reproduced/live/strict-b2 --model gemma4:12b --num-ctx 32768 --num-predict 3000 --no-thinking --evidence-mode approximate --human-calibration --strict-rubric
```

For the later scan, use Git and start the grader and scanner in separate terminals. A GitHub CLI login or `GH_TOKEN` is optional for higher read-only API limits. The frozen cohort keeps the original observation cutoff. The grades accepted first can change on a fresh run.

```sh
python -B src/run_final_pass.py grade --output outputs/live_final_pass --legacy-cache outputs/followup_cached_2026-11-16 --stop-after-grades 500
python -B src/scan_live_followups.py --grade-run outputs/live_final_pass --legacy-cache outputs/followup_cached_2026-11-16 --until-grades 500
```

[FINAL_PASS.md](FINAL_PASS.md) covers review files and resuming. For the historical API pass, install the DuckDB CLI as well, obtain the release files, and run the original collection entry point with a fresh directory:

```sh
python -B src/followup_fix_detection.py --phase all --as-of 2026-11-16T05:00:00Z --scores outputs/spec_scores_human_calibrated_50_2026-11-11.csv --output reproduced/live/github_pass
```

The separate six-implementation pilot can be rebuilt from its preserved metadata and decisions with `python research/rq1_followup_verification/build_results.py --output reproduced/pilot`. See the [pilot notes](research/rq1_followup_verification/SUMMARY.md). The larger December review folders retain candidate and branch inventories. The reported decisions come from the saved case-by-case review.

## Files and submission

`src/`, `research/`, `prompts/`, and `tests/` contain the pipeline, analysis, grading protocols, and tests. `outputs/` contains the report and saved inputs. `frozen/input_manifest.json` documents checksums and provenance. The package keeps the needed derived columns and evidence references. It omits downloaded repository clones, raw upstream artifacts, API response caches, and local credentials.

Submit the [SpecMine repository link](https://github.com/jneto508/specmine) with the report and slides. Course staff need access to the repository to run the replay.

