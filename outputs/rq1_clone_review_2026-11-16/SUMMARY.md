# SpecMine RQ1 clone and model review

The run screened all 19 validated implementation anchors in the 50-specification scored cohort and three earlier pilot implementations used as controls. The scored anchors include eight PRs and eleven commit-based mappings. One commit was first integrated through a branch merge, so its observation window begins at that merge and the original SHA is preserved. The other 31 scored specifications have 16 ambiguous implementation mappings and 15 unmatched mappings.

The scoped screen found **439 candidate integrations** in the scored cohort. It saved evidence for **92** of those candidates, using up to six per specification. Git collection, evidence extraction, and cleanup took **198.31 seconds** across all 22 anchors, including the branch-merge retry. All temporary clones were removed. Seven scored implementations had an elapsed 180-day window at the November 16 cutoff. Full-window fix counts are blank because discovery and review coverage remain partial.

## Verified findings

Three fixes are verified in the scored cohort, including two newly adjudicated fixes.

- **TypeMD #254 → #337.** The implementation added template rows with negative sentinel values. The existing delete handler ignored negatives, so pressing `d` on a new template row did nothing. Issue #317 reproduced the behavior. The corrective PR added a template-delete confirmation path and regression tests. [Implementation](https://github.com/typemd/typemd/pull/254/files) · [Issue](https://github.com/typemd/typemd/issues/317) · [Fix](https://github.com/typemd/typemd/pull/337/files)
- **CodeURJC Slidev `8222693` → `b487246`.** The paste-image implementation introduced a global Vite alias that also intercepted Vue layout images. The fix limited resolution to generated Slidev markdown and frontmatter imports. GitHub's commit-to-PR endpoint returned an empty list for the single-parent landed fix, so it counts once by SHA. [Implementation](https://github.com/codeurjc/codeurjc-slidev/commit/82226939866d553c37c1312e3df6d365590f3f4e) · [Fix](https://github.com/codeurjc/codeurjc-slidev/commit/b487246d889b97225cdcbb158f76f03343cbd9d9)
- **Card Game Simulator #443 → #444.** The run recovered the earlier adjudication of a primary card dropped when explicit card backs mixed valid and empty values. [Fix](https://github.com/finol-digital/Card-Game-Simulator/pull/444/files)

The independent pass also found the LazySSH list-command defect was present before its focal implementation and left one TDX hourly-bar fix ambiguous because the generic period mapping predates the focal merge. The evidence ledger records those decisions. Regression tests in upstream changes were inspected where available.

## Local model evaluation

Gemma 4 12B through local Ollama reviewed 13 labeled controls without seeing their labels, plus eight scored-cohort candidates. Median inference time was **26.62 seconds per candidate**. The reviewer received the implementation and candidate Git diffs, messages and cached PR descriptions where available. A proposed confirmation required a verbatim changed line from both patches. Proposals did not change verified counts.

| Earlier adjudication | Proposed confirmed | Proposed unrelated | Proposed ambiguous |
| --- | ---: | ---: | ---: |
| Confirmed | 1 | 1 | 3 |
| Unrelated | 0 | 5 | 1 |
| Ambiguous | 0 | 1 | 1 |

The raw model called four of five known fixes confirmed and also called two other controls confirmed. The quote check held back those two calls and three known fixes. The model suggested both new scored fixes before the quote check, and both required independent patch review to verify. The sample is deliberately small and enriched for known fixes and plausible hard negatives. It supports using the model to prioritize and explain candidates, with independent review for counting.

## Candidate discovery and reproducibility

The initial screen uses the existing focal path scope, exact renames, and references in commit messages. It can miss fixes that change other paths or refer to the implementation only from an issue or PR description. A replay on pinned control branches without seeding known fix SHAs found four of five known fixes with the original scope. Adding all changed source and configuration paths recovered the missing Flydigi fix, and increased Dashboard's candidate queue from 168 to 641 without finding another labeled fix there. This supports testing a targeted scope expansion, especially when the focal path list is incomplete. [Replay results](retrieval_scope_check.json)

The evidence packs contain bounded patch excerpts. Large PRs can put the deciding hunk outside an excerpt. A second pass should extract the implicated function, its implementation-parent version, and the regression test before asking for a final decision. Direct-commit PR membership and ambiguous anchors still need targeted GitHub checks where local history is insufficient. Git committer time is used as a landing proxy when verified merge metadata is unavailable.

From the project root, run the collector with a fresh output directory and the same cutoff to reproduce the collection method. Run the model stage with `--review-limit 0` and explicit `--include-sha` prefixes to reproduce the targeted model sample. The journal records the exact candidate SHAs and responses. Use the exported evidence and recorded branch heads to audit the original run.

```powershell
.\.venv\Scripts\python.exe -X utf8 -B .\src\rq1_clone_review.py collect --output .\outputs\rq1_clone_review_replay --as-of 2026-11-16T05:00:00Z --evidence-per-spec 6
.\.venv\Scripts\python.exe -X utf8 -B .\src\rq1_clone_review.py review --output .\outputs\rq1_clone_review_replay --review-limit 0 --include-sha 8fbd1e4f --include-sha 45ecc1c0 --include-sha deb329fd --include-sha 5296428e --include-sha 937f9e1e --include-sha 28b2613d --include-sha b487246d --include-sha 2b6abb35
```

[Per-specification results](per_specification_results.csv) · [Candidate review ledger](candidate_reviews.csv) · [Independent adjudications](independent_adjudications.json) · [Evidence packs](evidence.json) · [Model output journal](model_reviews.jsonl)
