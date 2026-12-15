# RQ1 follow-up fixes, second-stage pilot

All **6 of 6** previously confirmed implementation PRs matched upstream GitHub IDs, merge SHAs, timestamps, and target branches. All six 180-day windows had elapsed by the frozen cutoff of `2026-11-16T00:00:00Z`. The screen produced **278 candidate records**. It confirmed **2**, rejected **24** as unrelated to the focal implementation, and left **252** possible. The records comprise 182 verified PR identities and 96 first-parent integrations with unresolved PR mapping. Some unresolved integrations may belong to a PR already in the ledger.

| Specification | Implementation | First-parent integrations screened | Candidates | Confirmed | Unrelated | Possible |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Azure error execution order | #73 | 7 | 4 | 0 | 4 | 0 |
| Flydigi force feedback | #6 | 15 | 13 | 0 | 2 | 11 |
| Dashboard Windows server parity | #10 | 2,402 | 168 | 1 | 8 | 159 |
| dtwiz AWS Lambda instrumentation | #13 | 265 | 44 | 1 | 5 | 38 |
| OpenSpec OpenCode commands directory | #760 | 258 | 49 | 0 | 5 | 44 |
| moomoo account-ID precision | #6 | 5 | 0 | 0 | 0 | 0 |

The table counts adjudicated candidate records. The [results CSV](pilot_results.csv) leaves both full-window count fields blank for the four partial rows, including the two rows with a known confirmation. The Azure and moomoo rows have zeros under the pilot screen. `window_complete` records elapsed time. `coverage_status` records whether the pilot could finish its scoped review. Candidate and confirmed PR arrays contain repo-scoped PR numbers identified by the row's tool and repository. The [candidate ledger](candidate_ledger.csv) also carries GitHub IDs, landed SHAs, commit-only entries, evidence and classifications.

## Confirmed fixes

- **Dashboard #12** (GitHub ID `3577696452`) corrected a raw Windows entry path in the restart helper first added by #10. Its proposal identifies the parity change and the uncommon-drive Windows loader error. The patch wraps the affected entry path and adds regression coverage. A subsequent POSIX jiti fix traced to URL wrapping introduced by #12 and was rejected as an outcome of #10. [Implementation #10](https://github.com/BlackBeltTechnology/pi-agent-dashboard/pull/10/files) · [Fix #12](https://github.com/BlackBeltTechnology/pi-agent-dashboard/pull/12/files) · [Follow-up proposal](https://github.com/BlackBeltTechnology/pi-agent-dashboard/blob/cbb48278ed618eb6f810c3e1356ba081f81c85ff/openspec/changes/archive/2026-04-24-fix-windows-entry-script-url/proposal.md)
- **dtwiz #161** (GitHub ID `4057946002`) corrected production hostname routing introduced by the Lambda calls in #13. The original helper dropped the `live` subdomain for production apps hostnames. The bad mapping persisted to the fix parent. The patch switches the Lambda API calls to the correct helper and adds a test covering production hostnames and trailing slashes. [Implementation #13](https://github.com/dynatrace-oss/dtwiz/pull/13/files) · [Fix #161](https://github.com/dynatrace-oss/dtwiz/pull/161/files) · [Regression test](https://github.com/dynatrace-oss/dtwiz/blob/afda8373d86c7c1e99c482fd0a4425f2ea079391/pkg/installer/aws_lambda_test.go#L445)

## Method and remaining uncertainty

The screen joins the release on `(tool, repo_name, pr_number)`, then follows each implementation's first-parent target-branch history during `(merged_at, merged_at + 180 days]` in UTC. It combines exact code-path overlap, exact-content rename tracking, and verifiable PR, issue or commit timeline links. The shared Dashboard implementation is scoped to this package's 14 task-linked paths. Linked PRs use GitHub merge timestamps. Unmapped integrations use Git committer time as a proxy. SHA matching verifies PR identity. In the two repositories where the REST quota interrupted collection, GitHub merge search provided PR numbers and timestamps. PR page metadata verified IDs and SHAs for shortlisted records, and stage-one timeline evidence supplied structured references. Source coverage and pinned branch heads are in the [manifest](coverage_manifest.json). [GitHub PR metadata](https://docs.github.com/en/rest/pulls/pulls) · [GitHub timeline events](https://docs.github.com/en/rest/issues/timeline)

Path and reference matches can surface real fixes to earlier defects or unrelated features. For example, Flydigi #13 closes a real signal-race issue, but the vulnerable polling pattern predates #6. Possible labels preserve unresolved attribution, including candidates supported only by a path match. Rebase membership, modified renames, disjoint-path repairs, and fixes carried through other branches can require additional investigation. Confirmed decisions are based on targeted static review of the implementation, fix and upstream tests. No tests were executed on upstream projects. The results describe these six implementations only.

Replay the checked-in metadata from the dataset root with Python 3.11+, DuckDB and its Python timezone dependency. The frozen replay reproduced both CSVs and the manifest byte for byte.

```powershell
.\.venv\Scripts\python.exe -B research/rq1_followup_stage2/screen.py `
  --snapshot research/rq1_followup_stage2/metadata_snapshot.json.gz `
  --output research/rq1_followup_stage2_replay
```

For a fresh collection, run `collect.py --git-root <bare-clone-directory> --cache <metadata-directory>`. Use one bare clone per cohort repository named by replacing `/` with `__`. Then pass that cache and clone directory to `screen.py` with a new output directory. The collector uses paginated REST and accepts an existing `GITHUB_TOKEN` or `GH_TOKEN` when available. The frozen replay needs neither API access nor Git clones.
