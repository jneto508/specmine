# Initial feasibility findings

## Local release audit

The July 2026 release contains no PR review-comment table or text. Its PR layer
contains PR metadata and per-file change records only. Therefore, review-comment
analysis requires a separate GitHub collection.

Recomputing package directories directly from `openspec_artifact_files.parquet`
produced the following snapshot-specific counts:

| Measure | Count |
|---|---:|
| Artifact directories | 94,092 |
| Directories with proposal, design, and tasks | 78,416 |
| Complete directories with all three contents fetched | 77,907 |
| Co-change candidate package–PR pairs | 5,126 |
| Complete packages with at least one candidate PR | 4,504 |

These differ slightly from the earlier exploratory counts in the project context
(93,427 directories, 77,895 complete packages, 5,130 candidates). The likely
causes are differing path/availability rules or an earlier snapshot/query. The
study must publish and freeze one extraction rule; `specmine_analysis.sql` is
that rule for this workspace. Counts alone should not be reconciled by deleting
cases without a documented criterion.

## Five-PR live-comment feasibility check

On 2026-11-08, a purposive check queried five candidate PRs from five distinct
repositories through GitHub:

| PR | Result relevant to comment study |
|---|---|
| `atilladeniz/Kubeli#122` | No comments returned. |
| `SHUD-System/rSHUD#19` | Several detailed top-level comments, largely labeled as reviewer-agent reports; no file path on those comments. |
| `canonical/identity-platform-login-ui#907` | Rich review history, including inline comments on both implementation code and an OpenSpec `design.md`; also bot reviews, human reviews, replies, and review-level summaries. |
| `gonewest818/dimmer.el#83` | No comments returned. |
| `aehrc/sof-mssql#12` | One detailed review-level approval, but no attached file path. |

This tiny purposive check is not an estimate of prevalence. It establishes that
the conditional RQ2 is technically possible for at least some PRs, and that a
naive “all comments” analysis would be invalid. The collection/codebook must
distinguish:

- inline review comments (`path` present) from top-level conversation comments
  and review summaries;
- initial feedback from replies and author-resolution messages;
- human reviewers from bots/agents;
- specification paths from code paths;
- substantive feedback from empty approvals and generated overview text;
- independent comments from multiple comments in the same thread/review/PR.

The strongest design is a within-PR comparison restricted to PRs that have at
least one substantive human inline comment on a spec file and at least one on a
code file. This improves comparability but changes the estimand: results apply
to mixed-comment PRs, not all SpecMine PRs.

## Immediate decisions

1. Proceed with the 50-package pilot for link validation and rubric calibration.
2. Do not score outcomes until implementation links are confirmed.
3. For RQ2, first run a census-style count of comment availability over the
   candidate PR frame; do not collect full bodies for every PR until retention,
   bot filtering, and ethics rules are fixed.
4. Treat sentiment as secondary. The observed comments show why: highly
   consequential correctness findings often use neutral technical language.

