#!/usr/bin/env python3
"""Export conservative follow-up candidates; this does not label fixes."""
from __future__ import annotations

import argparse
import csv
import tempfile
from pathlib import Path

from common import OUTPUTS, ROOT, atomic_csv, run_duckdb, stable_spec_id


def main() -> None:
    ap=argparse.ArgumentParser(); ap.add_argument("--limit",type=int,default=200); ap.add_argument("--window-days",type=int,default=180); args=ap.parse_args()
    OUTPUTS.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=OUTPUTS) as tmp:
        raw=Path(tmp)/"candidates.csv"
        sql=f"""
        COPY (
        WITH packages AS (
          SELECT repo_name, regexp_replace(file_path,'/[^/]+$','') change_dir
          FROM 'data/openspec_artifact_files.parquet' GROUP BY 1,2
          HAVING count(*) FILTER(WHERE kind='proposal.md')=1
             AND count(*) FILTER(WHERE kind='design.md')=1
             AND count(*) FILTER(WHERE kind='tasks.md')=1
             AND bool_and(fetch_status='done')
        ), initial AS (
          SELECT DISTINCT p.repo_name,p.change_dir,pr.tool,pr.id initial_implementation_pr_id,
                 pr.pr_number initial_pr_number,coalesce(pr.merged_at,pr.closed_at) initial_at
          FROM packages p JOIN 'data/pr_files.parquet' pf
            ON pf.repo_name=p.repo_name AND starts_with(pf.file_path,p.change_dir||'/')
          JOIN 'data/pull_requests.parquet' pr ON pr.tool=pf.tool AND pr.repo_name=pf.repo_name AND pr.pr_number=pf.pr_number
          WHERE pr.is_merged=1 AND pr.touches_code=1
        ), initial_files AS (
          SELECT i.*,pf.file_path FROM initial i JOIN 'data/pr_files.parquet' pf
            ON pf.tool=i.tool AND pf.repo_name=i.repo_name AND pf.pr_number=i.initial_pr_number WHERE pf.is_code=1
        ), later AS (
          SELECT i.repo_name,i.change_dir,i.initial_implementation_pr_id,i.initial_pr_number,i.initial_at,
                 pr.id candidate_subsequent_pr_id,pr.pr_number candidate_pr_number,pr.title,
                 coalesce(pr.merged_at,pr.closed_at) candidate_at,
                 count(DISTINCT pf.file_path) changed_file_overlap
          FROM initial_files i JOIN 'data/pr_files.parquet' pf ON pf.tool=i.tool AND pf.repo_name=i.repo_name AND pf.file_path=i.file_path AND pf.is_code=1
          JOIN 'data/pull_requests.parquet' pr ON pr.tool=pf.tool AND pr.repo_name=pf.repo_name AND pr.pr_number=pf.pr_number
          WHERE pr.pr_number<>i.initial_pr_number AND pr.is_merged=1
            AND try_cast(coalesce(pr.merged_at,pr.closed_at) AS TIMESTAMP)>try_cast(i.initial_at AS TIMESTAMP)
            AND try_cast(coalesce(pr.merged_at,pr.closed_at) AS TIMESTAMP)<=try_cast(i.initial_at AS TIMESTAMP)+INTERVAL {args.window_days} DAY
            AND regexp_matches(lower(coalesce(pr.title,'')), '\\b(fix|bug|regression|correct|repair|hotfix)\\b')
          GROUP BY ALL
        )
        SELECT *,date_diff('day',try_cast(initial_at AS TIMESTAMP),try_cast(candidate_at AS TIMESTAMP)) time_elapsed_days,
          'initial: package-path/code co-change; follow-up: code-file overlap + corrective title term' linkage_method,
          CASE WHEN changed_file_overlap>=2 THEN 'medium' ELSE 'low' END confidence_level,
          'Candidate only: shared implementation file(s) and corrective language; diff/manual validation required' explanation
        FROM later ORDER BY repo_name,change_dir,initial_at,candidate_at LIMIT {args.limit}
        ) TO '{raw.as_posix()}' (HEADER,DELIMITER ',');"""
        run_duckdb(sql)
        with raw.open(newline='',encoding='utf-8') as fh: rows=list(csv.DictReader(fh))
    for r in rows: r["spec_id"]=stable_spec_id(r["repo_name"],r["change_dir"])
    fields=["spec_id","repo_name","change_dir","initial_implementation_pr_id","initial_pr_number","candidate_subsequent_pr_id","candidate_pr_number","title","time_elapsed_days","changed_file_overlap","linkage_method","confidence_level","explanation"]
    atomic_csv(OUTPUTS/"implementation_candidates.csv",rows,fields)
    print(f"Wrote {len(rows)} unvalidated candidates to outputs/implementation_candidates.csv")


if __name__=="__main__": main()

