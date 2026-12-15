# SpecMine RQ1 follow-up fix detection

The run processed **50 scored specifications across 49 repositories** at the frozen UTC cutoff \`2026-11-16T05:00:00Z\`. All 50 scored bundles matched their released artifact hashes. The repository survey includes provisional retrieval ranges for unanchored cases. Only validated implementations enter outcome screening.

| Measure | Count |
| --- | ---: |
| Validated implementation mappings | 19 |
| Ambiguous implementation mappings | 16 |
| Unmatched implementation mappings | 15 |
| Repositories with a history attempt | 49 |
| Merged PRs retrieved across the repository survey | 1410 |
| Commit records retrieved across the repository survey | 585 |
| PRs with retrieved changed paths | 72 |
| Screened candidates | 41 |
| Confirmed corrective changes in the screened pool | 1 |
| Unrelated candidates | 7 |
| Ambiguous candidates | 33 |
| Reportable full-window counts | 0 |

## Method

DuckDB joined the scored paths and content hashes to released artifacts, then linked task paths and release PR rows using exact repository and file paths. The PR-to-file join used the tool, repository and PR number together. The traceability profile records which types and provenances occur in the full release. GitHub tasks-file history and implementation patches supplied upstream evidence. Reviews distinguish code integration, planning edits and archival moves.

Each eligible window begins at the final verified integration in its implementation episode. The scope is strictly after that timestamp through day 180, with an inclusive cutoff for observations to date. PR enumeration and branch histories run over the union of repository ranges. The screen combines scoped file overlap, same-repository references, issue and timeline metadata and corrective language. Positive calls require evidence of the introduced defect and its correction. Evidence is reviewed statically. Commit membership is matched by verified merge and PR-member identities, and an unknown association remains explicit.

## Confirmed examples

- **finol-digital/Card-Game-Simulator pr:444**. In #443 LoadCardFromJToken replaced the primary-card insertion condition with !hasUsableBacks or hasSingleNonEmptyBack. For a mixed explicit array with a valid ID and an empty string, that suppresses the original primary card and only creates suffixed variants. #444 restores unconditional primary-card creation for explicit backs and exercises mixed and multi-entry input in CardBacksTests. Count the restoration of the primary card. #444 also changes the separate legacy fallback policy, which the original scored design intentionally allowed. [Corrective change](https://github.com/finol-digital/Card-Game-Simulator/pull/444)

## Counts by validated specification

An em dash represents a withheld count. The results CSV includes all scored specs, including unanchored cases.

| Specification | Implementation | Day 180 | Verified to date | Full 180 days | Coverage |
| --- | --- | --- | ---: | ---: | --- |
| finol-digital/Card-Game-Simulator / 2026-05-20-fix-card-back-persistence | #443 | 2026-11-18 | 1 | — | immature |
| aditrioka/nearyou-id / 2026-06-04-mobile-location-acquisition-tuning | #147 | 2026-12-01 | — | — | immature |
| cominotti/lushtext / 2026-05-28-replace-gtk-infobar | 80464c369a7a | 2026-11-24 | — | — | immature |
| qzw881130/AI-NovelFlow / 2026-03-03-character-voice-local-upload | #14 | 2026-08-29 | — | — | partial history or review |
| Niord/bluetti_connector / 2026-05-26-simplify-standalone-core-surface | 645918bcc682 | 2026-11-22 | — | — | immature |
| yasdef/yasdef-overmind / crp-118-step-7-mcp-placeholder-enrichment | dc26806e2fc1 | 2026-10-28 | — | — | partial history or review |
| typemd/typemd / 2026-03-18-issue-250-tui-template-management | #254 | 2026-09-13 | — | — | partial history or review |
| WENZIZZHENG/story-spec / add-chapter-draft-restore-diff | 510f34751b8f | 2026-12-06 | — | — | immature |
| Acerola-1/hagimi-monitor / 2026-06-10-redesign-settings-sidebar | 88a64562299e | 2026-12-08 | — | — | immature |
| Phunguy65/zero-meeting-system / 2026-04-27-web-meeting-room-live | #14 | 2026-10-28 | — | — | partial history or review |
| dhansak79/FocusIn / 2026-06-26-codescene-check-in-quality-workflow | #62 | 2026-12-23 | — | — | immature |
| codeurjc/codeurjc-slidev / 2026-07-08-add-image-paste | 82226939866d | 2027-01-04 | — | — | immature |
| susomejias/rembric / 2026-06-16-clarify-memory-search-tool-description | #172 | 2026-12-13 | — | — | immature |
| mist-trade/mist / 2026-06-27-connect-backend-to-datasource | 5bf8f0554880 | 2026-12-24 | — | — | immature |
| inventage-ai/asylum / 2026-06-17-agent-companions | 6437b220e02b | 2026-12-14 | — | — | immature |
| crsmithdev/edm / 2025-11-28-add-structure-analysis | 24d0992771a9 | 2026-05-27 | — | — | partial history or review |
| Bochner/lazyssh / 2025-10-12-remove-modes-add-wizard | #82 | 2026-04-10 | — | — | partial history or review |
| LisandroRomero/sdd-parcial1-gestion / 2026-05-06-setup-backend-infrastructure | 2433feba0cb5 | 2026-11-02 | — | — | partial history or review |
| microsoft-sgp/m365copilot-game / 2026-05-21-hydrate-challenge-start-from-session | 1fc383f3042b | 2026-11-16 | — | — | immature |

## Coverage and remaining work

7 validated windows have elapsed and 12 remain open. Complete REST PR pagination was recorded for 2 repositories. The public GitHub repository PR list finished pagination for 18 repositories as an alternative. Complete scoped REST commit history was recorded for 0 repositories. 0 PRs had independently verified complete file pagination. Public diffs and recent Atom-feed commits provide partial evidence. Recent-feed timestamps and missing parent lists are retained as source limitations.

The REST quota and public route throttling limited collection. Per-repository details distinguish access errors, site pagination, the configured evidence budgets and unavailable associations. The verification record covers reviewed candidates within the retrieved window. It leaves unreviewed candidates ambiguous and keeps missing full-window outcomes empty. Without complete outcomes the current run cannot estimate the relationship between quality and fix counts. [GitHub REST limits](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api) · [GitHub commits endpoints](https://docs.github.com/en/rest/commits/commits)

The reconciliation ledger preserves the five earlier verified pilot changes. **0** enter this scored cohort after exact spec and anchor checks.

For the next pass, resume history with authenticated GitHub access, expand file and commit pagination, and adjudicate the remaining scoped candidates and implementation anchors before deriving complete outcome counts.

## Deliverables

- [Implementation mapping](focal_change_mapping.csv) and [traceability profile](spec_links_profile.csv)
- [Repository PRs](repository_pr_inventory.csv) and [branch commits](repository_commit_inventory.csv)
- [Candidate ledger](candidate_changes.csv), [confirmed changes](verified_followup_fixes.csv), and [ambiguous candidates](ambiguous_candidates.csv)
- [Specification results](followup_fix_results.csv), [repository coverage](repository_coverage_audit.csv), and [specification coverage](focal_change_coverage.csv)
- [Pilot reconciliation](pilot_fix_reconciliation.csv), [run manifest](run_manifest.json), and [replay instructions](REPRODUCE.md)
- [Presentation chart](confirmed_followup_fixes.png) and [slide-ready summary](slide_summary.md)
