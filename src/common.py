from __future__ import annotations

import csv
import hashlib
import json
import re
import shutil
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
OUTPUTS = ROOT / "outputs"


def require_duckdb() -> str:
    exe = shutil.which("duckdb")
    if not exe:
        raise SystemExit("DuckDB CLI not found. Install with: brew install duckdb")
    return exe


def run_duckdb(sql: str) -> str:
    proc = subprocess.run(
        [require_duckdb(), "-no-agent", "-c", sql], cwd=ROOT, text=True,
        capture_output=True,
    )
    if proc.returncode:
        raise RuntimeError(proc.stderr.strip() or proc.stdout.strip())
    return proc.stdout


def stable_spec_id(repo: str, change_dir: str) -> str:
    digest = hashlib.sha256(f"{repo}\0{change_dir}".encode()).hexdigest()[:20]
    return f"openspec-{digest}"


def structural_features(text: str) -> dict[str, int]:
    lines = text.splitlines()
    lower = text.lower()
    return {
        "bundle_n_bytes": len(text.encode()),
        "bundle_n_words": len(re.findall(r"\b\w+\b", text)),
        "bundle_n_headings": sum(bool(re.match(r"^#{1,6}\s", x)) for x in lines),
        "bundle_n_checkboxes": sum(bool(re.match(r"^\s*[-*]\s+\[[ xX]\]", x)) for x in lines),
        "bundle_has_acceptance_criteria": int("acceptance criteria" in lower),
        "bundle_has_requirements": int(bool(re.search(r"\brequirements?\b", lower))),
        "bundle_has_edge_cases": int(bool(re.search(r"\bedge cases?\b", lower))),
        "bundle_n_clarification_markers": len(re.findall(r"(?i)\b(?:todo|tbd|needs clarification)\b", text)),
    }


def read_units(path: Path):
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                yield json.loads(line)


def atomic_csv(path: Path, rows: list[dict], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    with temp.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    publish_csv(temp, path)


def publish_csv(temp: Path, path: Path) -> None:
    """Publish a complete CSV even if a reader briefly holds it on Windows."""
    for delay in (0.05, 0.1, 0.2, 0.4, 0.8, 1.0):
        try:
            temp.replace(path)
            return
        except PermissionError as error:
            if getattr(error, "winerror", None) not in {5, 32, 33}:
                raise
            time.sleep(delay)
    try:
        temp.replace(path)
    except PermissionError as error:
        raise PermissionError(
            f"Could not update {path}. If it is open in Excel or a preview, close it and retry. "
            f"The previous CSV and the new snapshot at {temp} are still on disk."
        ) from error
