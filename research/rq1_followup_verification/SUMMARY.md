# RQ1 candidate verification

The verification pass reviewed all **252** previously possible records in the existing six-specification pilot. It confirmed **3** additional fixes, found **242** unrelated changes, and retained **7** ambiguous cases. Across all 278 ledger records there are 5 confirmed, 266 unrelated and 7 ambiguous classifications. A verified alias for Dashboard #610 reduces the unrelated count by one when counting changes by PR or landed SHA. The reviewed pool contains **5 confirmed fixes, 265 unrelated changes and 7 ambiguous changes** after that deduplication.

| Focal implementation | Reviewed change records after verified deduplication | Confirmed fixes | Unrelated | Ambiguous |
| --- | ---: | ---: | ---: | ---: |
| Azure/go-workflow #73 | 4 | 0 | 4 | 0 |
| flydigi-vader5 #6 | 13 | 1 | 12 | 0 |
| pi-agent-dashboard #10 | 167 | 3 | 159 | 5 |
| dtwiz #13 | 44 | 1 | 41 | 2 |
| OpenSpec #760 | 49 | 0 | 49 | 0 |
| moomoo-api-mcp #6 | 0 | 0 | 0 | 0 |

The [candidate CSV](candidate_verification.csv) preserves all 278 rows, including prior judgments and both commits associated with #610. `verified_pr_number`, `verified_github_pr_id` and `verified_pr_merge_sha` retain resolved identities. The original candidate columns preserve stage-two IDs for comparison. In the [per-specification CSV](per_specification_results.csv), `confirmed_fix_count` counts verified fixes among the screened candidates. `full_window_confirmed_fix_count` is blank for the four repositories whose discovery coverage remains partial. Zeros in the reviewed-pool column indicate no confirmed fixes in that pool.

## Confirmed fixes and attribution

- **Flydigi #6 → direct commit `5d8671d`**. #6 wired the previously unused hardware rumble sender into the virtual gamepad's new `poll_ff` path. The later patch reports disconnects and stuck vibration, adds the missing protocol checksum in that same sender, and rate-limits writes. The SHA lands on `main` inside the window. GitHub returned no associated PR, and its pull endpoint for the commit-message mention of #29 returned 404. The count uses the full landed SHA. [Implementation](https://github.com/BANANASJIM/flydigi-vader5/pull/6/files) · [Corrective commit](https://github.com/BANANASJIM/flydigi-vader5/commit/5d8671db056f786d0c708f5df30482167ef6e6ff)
- **Dashboard #10 → #36**. The new detached restart helper in #10 starts its ten-second health poll after spawn and records a failure in `restart.log`. The replaced shell script invoked start before entering its poll. #36 documents the new helper's false failure on slow healthy development boots, changes its polling deadline by mode, and adds assertions for both deadlines and the emitted log message. [Implementation](https://github.com/BlackBeltTechnology/pi-agent-dashboard/pull/10/files) · [Corrective PR](https://github.com/BlackBeltTechnology/pi-agent-dashboard/pull/36/files) · [Regression tests](https://github.com/BlackBeltTechnology/pi-agent-dashboard/blob/fa117b311184fc5c5c2b5de81f8d4c739cded178/packages/server/src/__tests__/restart-helper.test.ts)
- **Dashboard #10 → #814**. #10 extends the old Unix port sweep to Windows by adding `netstat` discovery and `taskkill` termination. The inherited sweep treats any listener on those ports as stale. #814 adds an ownership gate, tests the stop decision, and reports that a foreign-HOME server survives a manual check. Attribution covers the Windows behavior enabled by #10. [Implementation](https://github.com/BlackBeltTechnology/pi-agent-dashboard/pull/10/files) · [Corrective PR](https://github.com/BlackBeltTechnology/pi-agent-dashboard/pull/814/files) · [Stop tests](https://github.com/BlackBeltTechnology/pi-agent-dashboard/blob/0af1e28fcfa9ea48bc37d089acb6667865d57bd8/packages/server/src/__tests__/cli-stop.test.ts)
- **Prior confirmations retained.** Dashboard #12 corrects the entry-path handling introduced by #10. dtwiz #161 corrects production Lambda hostname routing introduced by #13. [Dashboard #12](https://github.com/BlackBeltTechnology/pi-agent-dashboard/pull/12/files) · [dtwiz #161](https://github.com/dynatrace-oss/dtwiz/pull/161/files)

## Unresolved cases and coverage

- **Dashboard #10** has five ambiguous cases. The restart and bridge races, port resolution, and later start detection span changes before and after #10. The Windows PATH-loss case has a documented failure and a repair in #724, but the faulty helper arrived with a separate platform change in the same large merge and the original parity launcher did not use it. [PATH issue #720](https://github.com/BlackBeltTechnology/pi-agent-dashboard/issues/720)
- **dtwiz #13** has two ambiguous cases. The archived spec leaves ESM support scope unclear. #33 changes Lambda and CloudFormation scheduling as part of a new watch/status flow without isolating a defect introduced by #13. [ESM commit](https://github.com/dynatrace-oss/dtwiz/commit/fa7015573dde0320d20dcff2db84742e4fb54137) · [Watch PR #33](https://github.com/dynatrace-oss/dtwiz/pull/33)
- Exact merge-SHA matching or a GitHub commit association identified the PR for 198 of the 252 reviewed records. For 53 records the PR mapping still lacks verification, and the confirmed Flydigi commit has an explicit empty association result. The review checked candidate PR descriptions and commit messages where available and opened linked issues needed to resolve scope. The evidence uses the pinned target-branch history, scoped patches, upstream test changes and reported reproductions. It does not include independent upstream test execution. Earlier candidate discovery may miss disjoint-path fixes, modified renames or changes that reached another branch. No new repositories or candidate rows were added.

## Replay and review method

Start from the stage-two ledger and its pinned branch heads. Check references in descriptions and messages, using issues or commit-to-PR lookup where attribution or membership depends on them. Verify the first-parent path and compare the implementation parent, landed implementation, fix parent and candidate. Use scope-specific functions and tests to distinguish a defect introduced by the implementation from a pre-existing defect or later feature. Preserve the review decision and evidence URL. Group proven PR member commits by `(tool, repo_name, pr_number)` and keep the full SHA for a direct integration.

The archived [reference and patch-region evidence](review_evidence.json.gz) and [review decisions](review_decisions.txt) reproduce the CSVs from the preserved stage-two files with Python 3.11 or newer. The replay requires no API access.

```powershell
.\.venv\Scripts\python.exe -B research/rq1_followup_verification/build_results.py --output research/rq1_followup_verification_replay
```
