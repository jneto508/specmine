-- Run from the dataset root with DuckDB. This pilot reads metadata only.
CREATE OR REPLACE TEMP VIEW rq1_seeds AS
SELECT * FROM (VALUES
  ('0verL1nk/PaperSage', 'openspec/changes/archive/2026-03-17-agent-centric-orchestration', 20),
  ('Azure/go-workflow', 'openspec/changes/archive/2026-05-05-errworkflow-execution-order', 73),
  ('BANANASJIM/flydigi-vader5', 'openspec/changes/add-uinput-ff-support', 6),
  ('BlackBeltTechnology/pi-agent-dashboard', 'openspec/changes/archive/2026-04-18-fix-windows-server-parity', 10),
  ('BlackBeltTechnology/pi-agent-dashboard', 'openspec/changes/add-connector-layer', 141),
  ('Litash/moomoo-api-mcp', 'openspec/changes/fix-account-id-precision', 6),
  ('Fission-AI/OpenSpec', 'openspec/changes/fix-opencode-commands-directory', 760),
  ('dynatrace-oss/dtwiz', 'openspec/changes/add-aws-lambda-instrumentation', 13)
) AS seeds(repo_name, change_dir, pilot_seed_pr);

CREATE OR REPLACE TEMP VIEW rq1_artifacts AS
SELECT s.*, a.id AS artifact_id, a.file_path, a.kind, a.content_sha, a.fetch_status
FROM rq1_seeds s
JOIN 'data/openspec_artifact_files.parquet' a
  ON a.repo_name = s.repo_name
 AND regexp_replace(a.file_path, '/[^/]+$', '') = s.change_dir
WHERE a.kind IN ('proposal.md', 'design.md', 'tasks.md');

CREATE OR REPLACE TEMP VIEW rq1_candidates AS
WITH pr_files AS (
  SELECT * FROM 'data/pr_files.parquet'
), artifact_hits AS (
  SELECT a.repo_name, a.change_dir, a.pilot_seed_pr, f.tool, f.pr_number,
         list(DISTINCT f.file_path ORDER BY f.file_path) AS touched_artifact_paths,
         list(DISTINCT f.change_status ORDER BY f.change_status) AS artifact_change_statuses
  FROM rq1_artifacts a JOIN pr_files f USING (repo_name, file_path)
  GROUP BY ALL
), resolved_tasks AS (
  SELECT DISTINCT a.repo_name, a.change_dir, r.resolved_path, r.anchor_sha
  FROM rq1_artifacts a
  JOIN 'data/openspec_code_refs.parquet' r
    ON a.repo_name = r.repo_name AND a.file_path = r.artifact_path
  WHERE r.exists_at_anchor = 1 AND r.resolved_path IS NOT NULL
), code_hits AS (
  SELECT h.repo_name, h.change_dir, h.tool, h.pr_number,
         list(DISTINCT f.file_path ORDER BY f.file_path) AS changed_code_paths,
         coalesce(list(DISTINCT t.resolved_path ORDER BY t.resolved_path)
           FILTER (WHERE t.resolved_path IS NOT NULL), []) AS matched_task_paths,
         coalesce(list(DISTINCT t.anchor_sha ORDER BY t.anchor_sha)
           FILTER (WHERE t.anchor_sha IS NOT NULL), []) AS matched_task_anchor_shas
  FROM artifact_hits h
  JOIN pr_files f USING (tool, repo_name, pr_number)
  LEFT JOIN resolved_tasks t
    ON h.repo_name = t.repo_name AND h.change_dir = t.change_dir
   AND f.file_path = t.resolved_path
  WHERE f.is_code = 1 AND coalesce(f.is_specdir, 0) = 0
  GROUP BY ALL
)
SELECT h.*, p.id AS release_pr_row_id, p.base_branch, p.n_files, p.files_status,
       try_cast(p.merged_at AS TIMESTAMPTZ) AS merged_at,
       c.changed_code_paths, c.matched_task_paths, c.matched_task_anchor_shas
FROM artifact_hits h
JOIN 'data/pull_requests.parquet' p USING (tool, repo_name, pr_number)
JOIN code_hits c USING (repo_name, change_dir, tool, pr_number)
WHERE p.is_merged = 1 AND p.touches_code = 1
  AND try_cast(p.merged_at AS TIMESTAMPTZ) IS NOT NULL;

SET TimeZone = 'UTC';
SELECT * FROM rq1_candidates ORDER BY repo_name, change_dir, merged_at, pr_number, tool;
