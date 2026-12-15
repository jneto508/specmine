# SpecMine pilot on Windows 11

This portable package contains 50 prebuilt OpenSpec bundles, so the 5 GB source
dataset is not required to run the grading pilot. It does not contain Ollama
model weights. All inference remains local.

## Requirements

- Windows 11, PowerShell, and enough free disk space for the selected model.
- For `gemma4:12b`, use a machine with substantially more than 8 GB RAM/VRAM
  available to Ollama. The original Mac could not load it with only 4.8 GiB free.
- Install Python 3.11 or newer from <https://www.python.org/downloads/windows/>.
- Install Ollama for Windows from <https://ollama.com/download/windows>.

## Automated environment setup

Extract the ZIP, open PowerShell in the extracted `specmine-portable` folder,
and run:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\setup_windows.ps1
```

Start Ollama if it is not already running, then download the requested model:

```powershell
ollama pull gemma4:12b
ollama run gemma4:12b "Reply with only: OK"
```

If the model reports insufficient memory, close other applications or use the
smaller model already tested by this project:

```powershell
ollama pull gemma4:e2b-it-qat
```

## Run and resume the pilot

```powershell
.\run_pilot.ps1 -Model "gemma4:12b" -Limit 5
```

The script reports each specification's start, attempts, retries, completion,
and elapsed time. During inference it reports activity every 10 seconds,
including waiting for Ollama, thinking, or generating the answer, plus counts
of received characters. These are activity updates, not a predicted completion
percentage for the current specification. Completed specifications show all
four scores and their average, plus overall batch progress. For more frequent
updates, pass `-ProgressInterval 5` to `run_pilot.ps1`.
The CSV is saved after each completed specification; failed
rows have blank scores and retain their error messages. Run the same command
again to reuse successful `cached` results and retry failed specifications. Use:

```powershell
.\run_pilot.ps1 -Model "gemma4:12b" -Limit 5 -Force
```

only when intentionally rescoring. Results are written to
`outputs\spec_scores.csv`, raw Ollama envelopes to `outputs\raw_scores`, and the
incremental SQLite cache to `outputs\score_cache.sqlite3`.

Original streamed bytes are saved incrementally in `.jsonl` sidecars, including
partial or malformed replies. An assembled `.json` envelope retains the full
answer, thinking, and final timing/token metadata and is saved before grading
JSON parsing and validation. Filenames include a run identifier so retries
never overwrite earlier run evidence. The graph uses only successful or cached rows with valid scores
and averages; rejected rows are excluded from its sample size.

The included cache contains results from `gemma4:e2b-it-qat`. Cache keys include
the model name, so `gemma4:12b` will create independent results without mixing
models.

## Optional speed and approximate-evidence modes

The default command retains the strict rubric and model-default thinking.
To test generation without thinking, with approximate evidence matching enabled:

```powershell
.\run_pilot.ps1 -Model "gemma4:12b" -Limit 5 -NoThinking -ApproximateEvidence -NumPredict 3000 -ProgressInterval 5
```

These switches work independently. Alternate modes have separate CSVs, raw
responses, SQLite caches, and graphs. The combined command uses
`outputs\no_thinking_approximate\`; no-thinking alone uses
`outputs\no_thinking\`; approximate evidence alone uses `outputs\approximate\`.
Existing strict-mode scores are preserved and are not reused as no-thinking or
approximate-mode grades. Each new configuration begins with its own cache.
Use `-Limit 50` after inspecting the small speed trial.

`-NumPredict` overrides the output token ceiling; otherwise `OLLAMA_NUM_PREDICT`
is used. Raising the ceiling allows longer output and can increase runtime.
Disabling thinking targets the reasoning overhead without shortening source text.

Approximate mode accepts formatting/case/punctuation differences or a close
contiguous source passage with at least 90% token-sequence similarity. This is
text similarity, not proof of semantic correctness. Short generic fragments and
unmatched broad paraphrases remain failures. The CSV preserves original model
wording in `*_model_evidence`, the actual source text in `*_evidence`, and match
details in `*_evidence_matches`. Non-exact matches set
`requires_evidence_review=True` and are labeled in the graph. This mode has its
own prompt version and makes explanations concise without changing score anchors.

Switches apply when starting a new process. A running batch continues with the
configuration it started with. Avoid running both batches at once on one GPU.

## Grade with the group's hand ratings

```powershell
.\run_pilot.ps1 -Model "gemma4:12b" -Limit 50 -NoThinking -ApproximateEvidence -HumanCalibration -NumPredict 3000 -ProgressInterval 5
```

`-HumanCalibration` uses the five examples from rows 2–6 of the group's
`pilot_50.xlsx` and adds them to the scoring prompt. The profile in
`research/human_calibration_v1.json` records the workbook hash, sheet and cell
references, raw scores, and notes. The examples use individual ratings on
clarity, specificity, traceability, and testability. The profile also records
the group's ratings on coverage, consistency, and feasibility.

When a rated example is itself being scored, the grader leaves that example out
of its prompt. Model scores and evidence come from the spec being evaluated.
The command above saves its results in
`outputs\no_thinking_approximate_human_calibrated\`.

## Use stricter score anchors

Add `-StrictRubric` to the pilot command. The grader uses criterion-specific
requirements for each score from 1 to 5. A 5 requires the full top anchor.
A 2 gives credit for useful direction with major gaps. A 1 applies when the
criterion has no usable information.

When a score of 1 reflects missing evidence, the grader accepts an empty
excerpt list with an explanation. The CSV lists the affected criteria in
`missing_evidence_criteria` and sets `requires_evidence_review=True`.
With the human calibration command above, this run writes to
`outputs\no_thinking_approximate_human_calibrated_strict_rubric\`.

## Full dataset work

This package intentionally omits the 5 GB source release. Copy the original
`data` directory and other release files separately only if you want to rebuild
bundles or implementation candidates. Scoring the included 50 bundles does not
need DuckDB or those files.

