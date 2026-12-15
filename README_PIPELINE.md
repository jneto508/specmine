# Local specification grading prototype

This prototype bundles complete OpenSpec proposal/design/tasks directories,
grades them through local Ollama only, caches results in SQLite, exports cautious
implementation candidates, and plots available score/structural correlations.
Original release files are read-only inputs.

## Setup

```bash
brew install duckdb ollama
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
ollama serve
ollama pull gemma4:12b   # only when you choose to download this large model
```

The requested model name is used as supplied. Confirm it exists in your Ollama
registry with `ollama list`; if that tag is unavailable, set `OLLAMA_MODEL` to an
installed local model. No cloud fallback exists.

## Pilot commands

```bash
python3 src/inspect_data.py
python3 src/build_spec_units.py --limit 50
OLLAMA_MODEL=gemma4:12b python3 src/score_specs.py --limit 5
# Run the same command again: successful rows report "cached".
python3 src/collect_outcomes.py --limit 200
python3 src/analyze.py
```

Use `--force` to rescore. `OLLAMA_NUM_CTX` (default 32768) controls model context;
use `--cached-only` to rebuild the CSV from validated cache entries without inference.
`MAX_INPUT_CHARS` (default 100000) is a conservative preflight guard. Oversized
documents receive `context_limit_exceeded` and are never silently truncated.
`OLLAMA_URL` defaults to `http://localhost:11434`.

Outputs are `spec_units.jsonl`, `spec_scores.csv`, `score_cache.sqlite3`, raw
successful model JSON under `outputs/raw_scores/`,
`implementation_candidates.csv`, and graphs under `outputs/graphs/`.

The candidate export is a feasibility aid, not outcome data. Do not interpret
its rows as verified fixes or relate them to rubric scores before link and diff
validation.
