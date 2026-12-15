# Reproduce the RQ1 run

Run from the dataset root with Python 3.11+, DuckDB and Matplotlib. The working entry point is `src/followup_fix_detection.py`. The `pipeline_sources` directory holds a snapshot of the executed code. The run manifest pins the score file by SHA-256 and the cutoff at `2026-11-16T05:00:00Z`, midnight in New York on November 16. The release Parquet files, first pilot JSONL and prior verification ledger supply the local inputs.

Rebuild the CSVs and chart from the checkpoints without network requests.

```powershell
.\.venv\Scripts\python.exe -B src/followup_fix_detection.py --phase build --offline
```

Resume collection using an existing authenticated GitHub CLI session or `GH_TOKEN` / `GITHUB_TOKEN` in the process environment.

```powershell
.\.venv\Scripts\python.exe -B src/followup_fix_detection.py --phase history --workers 5 --history-pages 50 --file-budget 500
```

Successful GitHub page projections are in `api_cache`. Cache keys separate routes, repository paths, date ranges and cursors. Repository checkpoints preserve data from earlier attempts for the same query bounds. An open or unanchored specification keeps a separate coverage state. Unauthenticated REST calls have a bounded budget. Recorded HTTP throttling or missing pages leave coverage partial.

Use `implementation_adjudications.csv` to record verified implementation PRs or commits, their integration branch, and reasoning. A standalone anchor also needs a verified commit-to-merged-PR lookup. Multiple review rows for one specification represent a jointly validated implementation episode. Run `--phase map` to incorporate mapping updates, then `--phase history`.

Use `evidence_queue.csv` to add a repository PR already in the validated window inventory and optional linked issue numbers. Run `--phase evidence` to collect those artifacts without another repository sweep. `followup_adjudications.csv` records candidate-level decisions with evidence and rationale. Build from these inputs with `--phase build`. The optional `coverage_adjudications.csv` contains `spec_id,evidence` for a fully reviewed window. Complete-window counts also require complete REST PR pagination and changed-file coverage, scoped commit history, and resolved relevant commit membership. Missing outcome counts are empty CSV fields.

The public GitHub PR list and diff routes supplement the REST collection. Recent Atom feed records are explicitly partial and retain their timestamp source. All network retrieval is read-only and uses GitHub-hosted data without repository cloning.
