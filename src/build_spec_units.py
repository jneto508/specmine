#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import tempfile
from pathlib import Path

from common import OUTPUTS, ROOT, read_units, run_duckdb, stable_spec_id, structural_features


def main() -> None:
    parser = argparse.ArgumentParser(description="Build traceable OpenSpec change bundles")
    parser.add_argument("--limit", type=int, help="Deterministic pilot limit")
    parser.add_argument("--output", type=Path, default=OUTPUTS / "spec_units.jsonl")
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    limit = f"LIMIT {args.limit}" if args.limit is not None else ""
    with tempfile.TemporaryDirectory(dir=OUTPUTS) as tmp:
        raw = Path(tmp) / "raw.jsonl"
        sql = f"""
        COPY (
          WITH a AS (
            SELECT repo_name, regexp_replace(file_path, '/[^/]+$', '') change_dir,
                   kind, file_path, content, content_sha, fetch_status,
                   n_tasks, n_tasks_done, n_code_refs
            FROM 'data/openspec_artifact_files.parquet'
          ), p AS (
            SELECT repo_name, change_dir,
              list(struct_pack(kind := kind, path := file_path, content := content,
                               content_sha := content_sha) ORDER BY
                   CASE kind WHEN 'proposal.md' THEN 1 WHEN 'design.md' THEN 2
                             WHEN 'tasks.md' THEN 3 ELSE 4 END, file_path) docs,
              count(*) FILTER (WHERE kind='proposal.md') np,
              count(*) FILTER (WHERE kind='design.md') nd,
              count(*) FILTER (WHERE kind='tasks.md') nt,
              bool_and(fetch_status='done') all_fetched,
              count(*) FILTER (WHERE content IS NOT NULL AND length(content)>0) populated,
              max(n_tasks) FILTER (WHERE kind='tasks.md') n_tasks,
              max(n_tasks_done) FILTER (WHERE kind='tasks.md') n_tasks_done,
              max(n_code_refs) FILTER (WHERE kind='tasks.md') n_code_refs
            FROM a GROUP BY repo_name, change_dir
          )
          SELECT * FROM p
          WHERE np=1 AND nd=1 AND nt=1 AND all_fetched
            AND populated>=3
          ORDER BY hash(repo_name || ':' || change_dir) {limit}
        ) TO '{raw.as_posix()}' (FORMAT JSON);
        """
        run_duckdb(sql)
        count = 0
        with raw.open(encoding="utf-8") as src, args.output.open("w", encoding="utf-8") as dst:
            for line in src:
                item = json.loads(line)
                sections, paths, artifact_ids = [], [], []
                for doc in item.pop("docs"):
                    sections.append(f"===== {doc['kind']} ({doc['path']}) =====\n\n{doc['content'].strip()}")
                    paths.append(doc["path"])
                    artifact_ids.append(doc.get("content_sha"))
                text = "\n\n".join(sections) + "\n"
                item.update({
                    "spec_id": stable_spec_id(item["repo_name"], item["change_dir"]),
                    "source_paths": paths,
                    "artifact_content_shas": artifact_ids,
                    "text": text,
                    "document_hash": hashlib.sha256(text.encode()).hexdigest(),
                    **structural_features(text),
                })
                dst.write(json.dumps(item, ensure_ascii=False) + "\n")
                count += 1
    print(f"Wrote {count} bundles to {args.output.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
