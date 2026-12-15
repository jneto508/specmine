# SpecMine replication package

CS 520, Fall 2026 · Declan Daley, Joshua Neto, and Alexandre Banos

This repository supports the final report, **Scoring OpenSpec Packages and Tracing Follow-Up Fixes in SpecMine**, and the grade-versus-follow-up chart from the presentation. It contains the original collection and grading scripts, scoring prompts, saved grades and review decisions, and the report source and PDF.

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
| Table 1. Grading outcomes | `table_1_grading.csv` | Four scoring runs |
| Table 2. Scores by rubric item | `table_2_rubric_dimensions.csv` | Two strict scoring runs |
| Table 3. Coverage by pass | `table_3_collection_coverage.csv` | November API summary, clone ledger, and cached Git audit |
| Table 4. First eleven complete windows | `table_4_initial_windows.csv` | December continuation ledger |
| Table 5. Ten fixed-order windows | `table_5_fixed_order_windows.csv` | Fixed-order window audit |
| Table 6. Landing grade and fix comparison | `table_6_landing_grade_comparison.csv` | Paired landing grades and complete windows |
| Table 7. GitHub review coverage | `table_7_review_coverage.csv` | PR-by-PR review counts |
| Table 8. First nine verified fixes | `table_8_verified_fix_evidence.csv` | November decisions, case notes, and original and corrective revisions |
| Timing of the first fixes | `november_fix_timing.csv` | Candidate dates and decisions |
| 500-spec presentation figure | `figure_grades_and_followup.png`, the corresponding vector PDF, and chart CSVs | Saved grades and screening ledgers |
| Spearman correlations | `spearman.csv` | Coded follow-up signal and four component grades |
| Other reported totals | `report_results.json` | Grading comparisons, review summaries, and benchmark timings |

The source of the report is `outputs/SpecMine_Final_Report.tex`. Use `tectonic outputs/SpecMine_Final_Report.tex` to build it, or open the included PDF. The replay writes the computed outputs separately for comparison.

### How we counted cases

- Grades use the average of four integer rubric scores. We count accepted grades and compare matching spec IDs when studying a change in rubric.
- The larger scan uses a file overlap or a reference to the implementation along with corrective language. We leave out candidates the reviewer ruled unrelated. We count a zero only after a complete review of the 180-day window.
- The rank correlation uses 227 specs. The positive group has 9 specs with a verified fix and 145 with an unverified candidate. The other group has 9 completed windows with zero fixes and 64 screens with no qualifying signal. We exclude 273 specs without a usable link. The code uses average ranks for ties and 99,999 two-sided permutations with seed 20261215.
- The separate 50-spec audit contributes 21 cases with both a landing-text grade and a complete 180-day review. Eighteen had an original grade on the same text as the landing grade.
- Each inline thread is counted once using its opening comment. The review coverage table uses the 11 validated implementation PRs. The five-PR purposive pilot has its own label.
- For a verified fix, the original patch must show what the spec introduced and the later patch must show the repair. The evidence appendix lists case notes and links for each of the first nine fixes.

## Get the full release and audit the input counts

Our raw input was the July 2026 SpecMine v1.0 Parquet release. Follow the SpecMine download on the [MSR 2027 Mining Challenge page](https://2027.msrconf.org/track/msr-2027-mining-challenge), which points to [Zenodo DOI 10.5281/zenodo.22102779](https://doi.org/10.5281/zenodo.22102779). A course-provided copy of the same release works too. Extract the Parquet files into `data/` at the repository root, or pass their directory with `--data`. The exact file names, sizes, and hashes are in `frozen/release_manifest.json`. We use the Parquet exports. The MySQL, CSV, and JSONL downloads are optional. See `LICENSE-SPECMINE.txt` for dataset attribution and the release license.

The raw release audit needs `openspec_artifact_files.parquet`, `pr_files.parquet`, and `pull_requests.parquet`. With the virtual environment's Python, run:

```sh
python -B release_tools.py audit --data data --output reproduced/dataset_audit.json
```

This verifies the saved SHA-256 hashes and recomputes the report's release counts. The original directory query retains PR metadata in its distinct rows, yielding 5,126 rows. Collapsing those to unique repository, spec-directory, and PR-number keys yields 5,125. The stricter exact-artifact join yields 5,049 keys. The raw files are about 1.6 GB in total. The repo includes the derived scoring and review evidence needed for the quick replay. The saved Parquet audit is in `frozen/dataset_audit.json`.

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

Course staff need access to the Git repository you submit. From the Git copy of this package, add the destination you plan to share, push the `main` branch, and submit the resulting repository link.

```sh
git remote add submission <repository-url>
git push -u submission main
```

