# RQ1 temporary clone benchmark

Ten implementation PRs were scheduled. 10 completed history screening. The observation cutoff was 2026-11-16T05:00:00Z.

Successful cases took **1.82 seconds median**, **1.10 to 3.36 seconds**, including cleanup. The sequential elapsed sum for all attempts was **19.78 seconds**.
The largest initial clone occupied **10.95 MiB**. Reported sizes measure the local Git database on disk.

The scan found **380 candidate integrations** and recovered **5 previously confirmed fixes**. The 180-day window had elapsed for 6 screened cases.

| Implementation | Clone s | History s | Patch sample s | Cleanup s | Clone MiB | Total s | Candidates |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| finol-digital/Card-Game-Simulator #443 | 1.77 | 0.18 | 0.64 | 0.02 | 4.74 | 2.63 | 17 |
| aditrioka/nearyou-id #147 | 1.04 | 0.19 | 0.62 | 0.02 | 2.26 | 1.89 | 38 |
| qzw881130/AI-NovelFlow #14 | 1.22 | 0.14 | 0.66 | 0.02 | 0.95 | 2.06 | 6 |
| typemd/typemd #254 | 0.94 | 0.15 | 0.63 | 0.02 | 0.71 | 1.75 | 36 |
| Phunguy65/zero-meeting-system #14 | 0.93 | 0.13 | — | 0.02 | 0.60 | 1.10 | 0 |
| dhansak79/FocusIn #62 | 0.86 | 0.13 | 0.64 | 0.02 | 0.37 | 1.67 | 1 |
| susomejias/rembric #172 | 1.04 | 0.24 | 0.63 | 0.02 | 2.22 | 1.95 | 64 |
| Bochner/lazyssh #82 | 0.86 | 0.13 | 0.62 | 0.02 | 0.28 | 1.65 | 10 |
| BlackBeltTechnology/pi-agent-dashboard #10 | 1.71 | 0.93 | 0.68 | 0.02 | 10.95 | 3.36 | 164 |
| dynatrace-oss/dtwiz #13 | 0.89 | 0.16 | 0.63 | 0.02 | 0.65 | 1.71 | 44 |

## What the benchmark measures

Git clones one base branch with commit and tree history, omits tags and file blobs initially, and creates no working checkout. A first-parent scan retrieves path changes, exact-content renames and implementation PR mentions. Git fetches a sample patch's blobs on demand. Each temporary clone is removed before the next case starts.

The CSV uses the existing four calibrated scores for scored cases. The two previously reviewed control PRs exercise retrieval and timing and have blank score fields.

## Counting a follow-up fix

Count a change when the evidence identifies a defect introduced by the focal implementation and shows that the later integration repairs or reverts that exact behavior within 180 days after the implementation merge. A merged PR counts once, including its member commits. A separately landed commit counts once by SHA when its standalone status has been verified. File overlap and references retrieve candidates, and corrective language helps prioritize patch review.

The benchmark reuses independently adjudicated fixes only when their verified landed SHA is found in the target branch window. Git committer time is a proxy for other integrations. The benchmark times a sample patch fetch, while complete causal review and PR or issue reconciliation require separate work. Full-window counts are blank because the benchmark is a coverage and timing check.

[Timing and score CSV](clone_benchmark.csv) · [Candidate SHA ledger](clone_candidates.csv)
