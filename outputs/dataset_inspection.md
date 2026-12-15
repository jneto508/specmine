# Dataset inspection

Audit date: 2026-11-10. The audit queried the released Parquet files directly
with DuckDB. No source data was modified.

## Inventory and schemas

| Table | Rows | Relevant key/content |
|---|---:|---|
| `spec_files` | 470,795 | `file_url_sha16` spine key; repo/path/provenance; text is external |
| `spec_content_features` | 468,307 | one structural feature row per available `file_url_sha16` |
| `spec_links` | 2,421,323 | `spec_url_sha16`, typed `rel`, target, provenance |
| `spec_file_commits` | 780,335 | file key plus ordered commit history |
| `kiro_files` | 98,574 | repo/path/feature metadata; no content column |
| `openspec_artifact_files` | 266,230 | repo/path/kind and raw Markdown `content` |
| `openspec_code_refs` | 435,401 | artifact path to named/resolved code path at anchor SHA |
| `pull_requests` | 5,992 | key `(tool, repo_name, pr_number)`; metadata and churn |
| `pr_files` | 348,141 | same PR key plus changed path and spec/code flags |
| `repo_trees` | 73,030 | repository tree-fetch metadata |

The physical Parquet schemas agree with `DATA_DICTIONARY.md`. DuckDB reads
integer/boolean-like fields as `BIGINT` and text as `VARCHAR`. There is no
DuckDB database in this release; the Parquet files are queryable directly. A
MySQL dump is supplied separately.

## Specification text and unit of analysis

Broad-census Markdown is in `specs.jsonl.gz` and joins to `spec_files` by
`file_url_sha16`. OpenSpec Markdown is directly in
`openspec_artifact_files.content`. OpenSpec is the better initial pilot because
the parent path is an explicit change directory containing typed artifacts.

Grouping OpenSpec rows by `(repo_name, parent(file_path))` gives 94,092 change
directories. There are 78,416 directories containing exactly one each of
`proposal.md`, `design.md`, and `tasks.md`; no directory duplicates one of these
core kinds. Under the implemented rule (all rows fetched and all three core
contents nonempty), 77,882 bundles are gradeable. Each bundle preserves labeled
sections and paths. Its stable ID is `openspec-` plus the first 20 hex characters
of SHA-256 over `repo_name + NUL + change_dir`; the complete text gets a separate
SHA-256 document hash.

The OpenSpec artifact rows do **not** join to `spec_files` on
`(repo_name, file_path)` (0 of 266,230 rows). Consequently there is no defensible
key from this pilot to `spec_content_features` or `spec_links`. The pipeline
computes separately named `bundle_*` structural measures from bundle text; it
does not present them as released SpecMine features or quality scores.

## Joins and traceability

- Broad census: `spec_files.file_url_sha16 = spec_content_features.file_url_sha16`
  and `spec_links.spec_url_sha16`; commit history also uses `file_url_sha16`.
- Repository-level layers share `repo_name`, but that alone is not an artifact
  relationship.
- PR metadata joins file changes on `(tool, repo_name, pr_number)`.
- An OpenSpec package can be linked to a PR when a `pr_files.file_path` is inside
  its exact change directory. Requiring a merged PR with code changes yields a
  co-change candidate, not proof that the PR implemented the proposal.
- `openspec_code_refs` explicitly records code paths named in tasks and whether
  they resolve at `anchor_sha`. It does not identify a PR or establish causality.

The release has 171,302 code-file change rows and 30,107 spec-file change rows.
Using complete P/D/T directories and merged code co-change gives 5,126 pairs in
the frozen `research/specmine_analysis.sql` extraction (4,504 packages). A
slightly broader rule without its complete-content constraints yields 5,139
pairs/4,509 packages, demonstrating why the extraction rule must be frozen.

## Explicit versus inferred relationships

Explicit: artifact membership in an exact OpenSpec directory; PR-to-changed-file
membership; typed references recorded in `spec_links`; task-to-code references;
and per-file commits. Inferred: that a co-changing PR is the initial
implementation; that a later PR touching the same code is related; and that a
later change is corrective. The dataset has no PR review comments or patch/diff
content, and its PR layer contains only spec-touching PRs rather than a complete
repository PR history. It therefore cannot establish complete follow-up-fix
counts or causal attribution without external collection and manual validation.

Key limitations are missing crosswalks between OpenSpec artifacts and the broad
census, incomplete PR observation, absence of issue/review/diff bodies, ambiguous
multiple candidate PRs, and right-censoring. Candidate later PRs exported by the
prototype require shared code paths plus corrective title language and remain
explicitly unvalidated.

