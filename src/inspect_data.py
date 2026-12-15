#!/usr/bin/env python3
"""Re-run the immutable release audit and print its core counts."""
from common import run_duckdb

print(run_duckdb("""
SELECT filename,count(*) rows FROM read_parquet('data/*.parquet',filename=true,union_by_name=true) GROUP BY filename ORDER BY filename;
WITH a AS (SELECT repo_name,regexp_replace(file_path,'/[^/]+$','') change_dir,kind,content,fetch_status FROM 'data/openspec_artifact_files.parquet'), p AS (SELECT repo_name,change_dir,count(*) FILTER(WHERE kind='proposal.md') np,count(*) FILTER(WHERE kind='design.md') nd,count(*) FILTER(WHERE kind='tasks.md') nt,bool_and(fetch_status='done') fetched,count(*) FILTER(WHERE content IS NOT NULL AND length(content)>0) populated FROM a GROUP BY 1,2) SELECT count(*) package_directories,count(*) FILTER(WHERE np=1 AND nd=1 AND nt=1) complete_pdt,count(*) FILTER(WHERE np=1 AND nd=1 AND nt=1 AND fetched AND populated>=3) gradeable FROM p;
"""))
print("Audit completed successfully; see outputs/dataset_inspection.md for interpretation.")
