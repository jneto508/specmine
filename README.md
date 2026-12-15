# SpecMine replication package

CS 520, Fall 2026 · Declan Daley, Joshua Neto, and Alexandre Banos

We graded 500 OpenSpec packages and looked for follow-up fixes in GitHub history. This repository has the code and saved records behind the report and the presentation chart. [Final report (PDF)](outputs/SpecMine_Final_Report.pdf) · [LaTeX source](outputs/SpecMine_Final_Report.tex)

## Reproduce the report tables and chart

Run these commands from the repository root with Python 3.11.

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

The script checks the saved input files and writes the results to `reproduced/`. After installing the Python dependencies, this step can run offline using just the files in this repo. The `--output PATH` option sets a different output folder.

| Report or presentation result | File generated in reproduced/ | Saved input |
|---|---|---|
| Table 1. Rubric score distribution | `report_rubric_distribution.csv` | Four rubric scores for each of the 500 accepted grades in `spec_status.csv` |
| Table 2. Verified follow-up fixes by grade | `report_verified_fixes_by_grade.csv` | Overall grades and distinct verified repair IDs in `spec_status.csv` |
| Table 3. Spearman correlations | `spearman.csv` | Grades and binary outcomes rebuilt from the screening ledgers |
| Review coverage for RQ2 | `table_7_review_coverage.csv` | PR-by-PR review counts in `rq2_review_coverage_2026-12-15.csv` |
| Timing of the first nine verified repairs | `november_fix_timing.csv` | Candidate dates and review decisions from the earlier audit |
| Overall mean grade and outcome totals | `report_results.json` under `final_scan` | Accepted grades and screening ledgers |
| 500-spec presentation figure | `figure_grades_and_followup.png`, its PDF, and the chart CSVs | Saved grades and screening ledgers |

To build the PDF from source, run `tectonic outputs/SpecMine_Final_Report.tex`. The earlier grading and 180-day window audits also have CSV outputs. The records for the TypeMD and LazySSH examples are in the [case decisions](outputs/rq1_clone_review_2026-11-16/independent_adjudications.json).

### What the results count

- We averaged the four rubric scores for each spec. We reused 57 grades where the spec text matched an earlier run and graded 443 more in the final pass.
- A verified fix needed evidence in both patches. The original patch showed what the spec introduced, and the later patch showed the repair. We found 12 verified repairs across nine specs. We only recorded a zero-fix outcome after reviewing the full 180-day window.
- For the correlation, we grouped the nine specs with a verified fix and the 145 with an unverified candidate. The other group had nine completed windows with zero fixes and 64 scans with no qualifying signal. We excluded 273 specs with no usable implementation link. The test uses average ranks for ties and 99,999 two-sided permutations with seed 20261215.
- For review coverage, we counted the opening comment of each inline thread in the 11 PRs with a validated implementation link. The review ledger also labels the five PRs we checked in a separate pilot.

## SpecMine data

We used the July 2026 SpecMine v1.0 Parquet release. For a run using the original data, extract the Parquet files into `data/` or pass their location with `--data`. The three files used by the release audit total about 1.6 GB. [SpecMine on Zenodo](https://doi.org/10.5281/zenodo.22102779) · [Release file names and hashes](frozen/release_manifest.json) · [Dataset license](LICENSE-SPECMINE.txt)

The raw release audit needs `openspec_artifact_files.parquet`, `pr_files.parquet`, and `pull_requests.parquet`. With the virtual environment's Python, run:

```sh
python -B release_tools.py audit --data data --output reproduced/dataset_audit.json
```

This verifies the file hashes and recomputes the counts from our [saved release audit](frozen/dataset_audit.json).

To restore the exact grading text from the release, run:

```sh
python -B release_tools.py hydrate --data data
```

This reconstructs the two earlier 50-spec batches and the 1,000-spec frozen cohort using the saved file paths and artifact hashes. It verifies every reconstructed bundle against its original text hash. The restored file paths are `outputs/spec_units.jsonl`, `outputs/spec_units_batch2.jsonl`, and `outputs/live_final_pass/cohort.json`.

## Optional live runs

The saved results are the basis for the report. A new run depends on the model responses and the GitHub history available at the time. New candidates still need to be checked against the original code change and the later patch.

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

## Repository contents

| Path | Contents |
|---|---|
| `src/`, `prompts/`, `tests/` | Collection and grading code, rubric text used by the model, and tests |
| `research/` | Early study protocol, pilot notes, and analysis scripts |
| `outputs/` | Report, saved grades, follow-up decisions, and review counts |
| `frozen/` | Input checksums and the file references used to recover spec text |

The [early protocol](research/RESEARCH_PROTOCOL.md) records our original plan. The final report describes the four-part rubric and the analyses we used.

