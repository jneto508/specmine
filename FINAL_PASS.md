# SpecMine final pass

Run these commands in the SpecMine project folder with Python 3.11 or newer, Git, the local Ollama app, and the existing `data` folder.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-final-pass.txt
ollama list
.\.venv\Scripts\python.exe -X utf8 -B src\run_final_pass.py all
```

The default model is `gemma4:12b`. If it is missing, run `ollama pull gemma4:12b` and make sure Ollama is running. On another platform, use the Python interpreter in your virtual environment.

The GitHub scan works without credentials. Supplying a GitHub token via `GH_TOKEN` gives the read-only API requests a higher rate limit. Use the current shell's environment or an existing GitHub CLI login for credentials. The run records pagination caps, quota errors and unavailable repositories. Rerun after the quota recovers to continue those scans.

## Run and resume

- Run `prepare` to build or reopen the 1,000-spec cohort and export the status sheet without starting Ollama or connecting to GitHub.
- Run `grade` for scoring, `scan` for GitHub history, `triage` for the model's candidate review, and `report` to apply saved review decisions and regenerate the CSVs. Each phase uses the same `--output` folder.
- Run `all` for scoring, GitHub history and candidate triage. Run the same command after an interruption. The cohort and observation date are fixed in `cohort.json`. Grades and Git screens are saved as they finish.
- To pause after 500 accepted grades, run `grade --stop-after-grades 500` with the same output folder. The total includes reused and newly accepted grades. For an active run, press **Ctrl+C** once, wait for the command to exit, then resume with the option. The parent run saves the combined grade export and stops before the GitHub phase. Later, run `all` without the option to finish the cohort.
- The default output folder is `outputs/final_pass_1000`. Use `--git-cache D:\SpecMine-Final-Git` to keep bare clones in a dedicated folder on another drive. Keep the same cache location on resume. The default uses a `git_cache` directory inside the output folder. A first run may take many hours and substantial disk space.
- To try a short run, add `--count 3 --output outputs/final_pass_smoke --triage-per-spec 1`. The main cohort stays in its own folder. Use `--triage-per-spec 0` for Git screening without candidate inference.

### Screen follow-ups while grading

Start this in a second terminal in the project folder while the grader runs.

```powershell
.\.venv\Scripts\python.exe -X utf8 -B src\scan_live_followups.py --until-grades 500
```

The scanner reads committed accepted grades from the grading cache, adds prior strict grades, and screens each newly accepted spec. It writes separate status and candidate files under `outputs/final_pass_1000/parallel_followups` and exits when it has attempted the GitHub screen for the first 500 accepted specs. Read `scan_progress.json` for queue counts. The scanner uses Git and the GitHub API. Candidate inference remains a separate step so Ollama can keep grading. Rerun the same scanner command to reuse completed scans and retry blocked ones.

## What's in the cohort

The script requires a fetched proposal, design and task list with source identifiers and enough prose for language screening. It checks each document's English confidence and screens blocks of prose for mixed language. It preserves the original text for grading, including the code examples. Language identification is automated. The confidence scores in `spec_status.csv` let you spot-check borderline cases.

Eligible earlier packages get priority. The script fills the remaining places in deterministic hash order from the existing SpecMine release. `previous_spec_selection.csv` records earlier packages and the reasons any were excluded. `prior_grades.csv` preserves the original rubric runs and marks exact text matches. `prior_landing_grades.csv` preserves the separate assessment of the spec text at implementation landing. The main grade reuses an accepted strict-rubric grade when the text hash matches. Every other selected spec goes through the same strict rubric and validation. The runner retries failures and exits with code 2 if any selected spec still lacks an accepted grade.

## Read the results

- `spec_status.csv` has all 1,000 rows from the start. It shows grading progress and errors, the grade source and four scores, the proposed or reviewed implementation, the audit cutoff and window, and the fix outcome.
- `grades.csv` contains the full scoring records and matched evidence. `summary.json` gives counts by status.
- `implementation_candidates.csv` records proposed landing commits and matching artifact and task paths. The scanner searches GitHub's public branch histories via bare Git clones and reads GitHub PR merge metadata. It records each proposed fix, matching files, independent decisions and model suggestions in `followup_candidates.csv`. It reads repository data without checking out or running the projects.
- A verified fix can appear while a 180-day count is still open. An inferred landing or model suggestion needs review. A 0 in `full_180_day_fix_count` requires a completed review. A blank count means the window is unresolved, still in progress, or blocked.

## Record new independent decisions

Save editable review CSVs in the run folder. Use the exact IDs and branch names from the audit exports. Provide an evidence-based reason in each row.

| File | Columns | When to use it |
|---|---|---|
| `implementation_reviews.csv` | `spec_id,implementation_sha,target_branch,reason` | Confirm which landed change implemented the spec. Rerun `scan` to review its window. |
| `fix_reviews.csv` | `spec_id,implementation_sha,candidate_sha,decision,reason` | Use `confirmed`, `unrelated` or `ambiguous` after checking that the implementation introduced the behavior the candidate changed. |
| `window_reviews.csv` | `spec_id,implementation_sha,branch_head,reason` | Record a completed check of the full 180-day window on that branch head, including the candidate search. |

Run `report` after adding fix or window decisions. A new full-window count requires an independently reviewed implementation, an elapsed window, a complete GitHub PR inventory with no unmatched merge records, disposition of every candidate in the screen, and a window review tied to the observed branch head. Pinned counts from the earlier audit are reused when the source bundle matches and the window falls within the cutoff. Branches and repositories that cannot be verified remain marked in the status file.
