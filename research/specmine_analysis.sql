-- Reproducible feasibility audit and sampling frame for the CS 520 study.
-- Run from the dataset root:
--   duckdb -no-agent < research/specmine_analysis.sql

CREATE OR REPLACE TEMP VIEW artifacts AS
SELECT
  repo_name,
  regexp_replace(file_path, '/[^/]+$', '') AS change_dir,
  kind,
  file_path,
  content,
  fetch_status,
  n_bytes,
  n_tasks,
  n_tasks_done,
  n_code_refs
FROM 'data/openspec_artifact_files.parquet';

CREATE OR REPLACE TEMP VIEW packages AS
SELECT
  repo_name,
  change_dir,
  max(CASE WHEN kind = 'proposal.md' THEN content END) AS proposal,
  max(CASE WHEN kind = 'design.md' THEN content END) AS design,
  max(CASE WHEN kind = 'tasks.md' THEN content END) AS tasks,
  count(*) FILTER (WHERE kind = 'proposal.md') > 0 AS has_proposal,
  count(*) FILTER (WHERE kind = 'design.md') > 0 AS has_design,
  count(*) FILTER (WHERE kind = 'tasks.md') > 0 AS has_tasks,
  bool_and(fetch_status = 'done') AS all_present_content_fetched,
  sum(coalesce(n_bytes, 0)) AS package_bytes,
  max(n_tasks) FILTER (WHERE kind = 'tasks.md') AS n_tasks,
  max(n_tasks_done) FILTER (WHERE kind = 'tasks.md') AS n_tasks_done,
  max(n_code_refs) FILTER (WHERE kind = 'tasks.md') AS n_code_refs
FROM artifacts
GROUP BY repo_name, change_dir;

-- A candidate means only co-change: a PR changed a path inside the package and
-- at least one code file outside the spec directory. It is not a validated
-- implementation link.
CREATE OR REPLACE TEMP VIEW candidate_package_prs AS
SELECT DISTINCT
  p.repo_name,
  p.change_dir,
  pr.pr_number,
  pr.title,
  pr.created_at,
  pr.merged_at,
  pr.n_files,
  pr.n_spec_files,
  pr.n_code_files,
  pr.additions,
  pr.deletions
FROM packages p
JOIN 'data/pr_files.parquet' pf
  ON pf.repo_name = p.repo_name
 AND (pf.file_path = p.change_dir OR starts_with(pf.file_path, p.change_dir || '/'))
JOIN 'data/pull_requests.parquet' pr
  ON pr.tool = pf.tool
 AND pr.repo_name = pf.repo_name
 AND pr.pr_number = pf.pr_number
WHERE p.has_proposal AND p.has_design AND p.has_tasks
  AND p.all_present_content_fetched
  AND pr.is_merged = 1
  AND pr.touches_code = 1;

SELECT 'all package directories' AS measure, count(*) AS n FROM packages
UNION ALL
SELECT 'complete P/D/T packages', count(*) FROM packages
 WHERE has_proposal AND has_design AND has_tasks
UNION ALL
SELECT 'complete packages with all content fetched', count(*) FROM packages
 WHERE has_proposal AND has_design AND has_tasks AND all_present_content_fetched
UNION ALL
SELECT 'candidate package-PR pairs', count(*) FROM candidate_package_prs
UNION ALL
SELECT 'complete packages with >=1 candidate PR', count(DISTINCT (repo_name, change_dir))
 FROM candidate_package_prs;

-- Deterministic pilot frame. It deliberately samples repositories first so a
-- single large repository cannot dominate. Manually validate links before any
-- package is admitted to the outcome analysis.
COPY (
  WITH eligible AS (
    SELECT
      c.*,
      row_number() OVER (
        PARTITION BY c.repo_name
        ORDER BY hash(c.repo_name || ':' || c.change_dir || ':' || c.pr_number::varchar)
      ) AS within_repo_rank
    FROM candidate_package_prs c
  )
  SELECT
    e.*,
    p.proposal,
    p.design,
    p.tasks
  FROM eligible e
  JOIN packages p USING (repo_name, change_dir)
  WHERE within_repo_rank = 1
  ORDER BY hash(e.repo_name || ':' || e.change_dir)
  LIMIT 50
) TO 'research/pilot_50.csv' (HEADER, DELIMITER ',');

