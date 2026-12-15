# Early SpecMine study protocol

This was our initial study plan. The [final report](../outputs/SpecMine_Final_Report.pdf) describes the four-category rubric, sample, and analyses used for the reported results.

## 1. Claims this release can and cannot support

The local SpecMine release supports a study of OpenSpec package quality,
candidate implementation PRs, changed files, and spec-file history. It does
not contain PR review-comment text, inline comment locations, review threads,
PR descriptions, issue bodies, or a general history of later code PRs.

Consequently:

1. RQ1 can proceed only after candidate implementation links are manually
   validated.
2. A corrective-outcome study requires additional GitHub data collection for
   later PRs/issues/commits, followed by manual outcome validation.
3. The proposed comparison of specification-review and code-review comments is
   infeasible from this release alone. It must be a separately collected study,
   not an analysis of PR titles or commit messages as proxies.

## 2. Refined research questions

**RQ1.** Among OpenSpec changes with a validated implementation PR, how are
human-rated specification-package quality dimensions associated with verified
corrective work during a fixed post-merge observation window?

**RQ2 (conditional extension).** Within PRs containing both specification and
code review comments, how does the distribution of manually coded feedback
types differ between comments attached to specification files and comments
attached to implementation files?

RQ1 is observational. Report adjusted associations with uncertainty; do not use
causal language such as “quality reduces bugs.”

## 3. Unit and eligibility

The unit is one `(repo_name, change_dir)` OpenSpec change package. A package is
eligible for rubric scoring when `proposal.md`, `design.md`, and `tasks.md` are
all present and their content was fetched successfully. The primary analytic
sample additionally requires one implementation PR rated “confirmed” under
Section 5.

Exclude duplicate/mirrored repositories, generated demonstration packages,
packages whose implementation predates the documents, and packages for which
multiple bundled changes make the focal implementation inseparable. Record an
exclusion reason; never silently drop a case because its quality or outcome is
hard to score.

## 4. Package-quality rubric

Score each dimension from 1 to 5 using the full package. Use `NA` only when the
dimension truly does not apply; missing expected evidence normally lowers the
score. Every score requires a short quotation or precise section reference.
Length, grammar, formatting polish, and template conformance are not quality by
themselves.

Common anchors apply to all dimensions:

- **1 — absent or seriously deficient:** evidence is missing, contradictory,
  or too vague to guide implementation.
- **2 — weak:** some useful evidence exists, but major gaps or ambiguities
  remain.
- **3 — adequate:** the central case is actionable; important details are
  present, with limited gaps.
- **4 — strong:** concrete and coherent coverage includes most relevant
  alternatives, constraints, and verification information.
- **5 — exceptional:** unusually precise, comprehensive, internally connected
  evidence leaves little consequential interpretation to the implementer.

### Q1 Clarity

Can a technically competent reader identify the intended change and distinguish
it from the current behavior? Penalize undefined project-specific terms,
unclear actors/objects, vague referents, and wording with materially different
plausible interpretations. Do not penalize necessary domain terminology that is
defined or evident in context.

### Q2 Specificity

Are behaviors, triggers, inputs, outputs, state transitions, error responses,
and boundaries concrete where relevant? A named goal without operational detail
is low specificity. Exact numbers are not required when a justified qualitative
constraint is appropriate.

### Q3 Coverage and completeness

Does the package cover the stated goal's main flow, alternatives, failure
modes, affected components, exclusions, migration/compatibility implications,
and relevant non-functional concerns? Completeness is judged against the
package's stated scope, not every conceivable feature.

### Q4 Testability

Could a reviewer decide whether the implementation satisfies the package?
Credit observable acceptance conditions, examples, scenarios, invariants, and
explicit verification tasks. “Works correctly,” “robust,” and similar claims
without observable criteria do not count.

### Q5 Internal consistency

Do proposal, design, tasks, and embedded requirement deltas agree about scope,
behavior, terminology, and implementation? A high score requires positive
cross-document coherence, not merely failure to notice a contradiction.

### Q6 Feasibility and constraints

Does the design acknowledge material dependencies, compatibility, security,
performance, data migration, rollout, or architectural constraints that are
relevant to this change? Score relevance-aware: do not demand database or
security discussion for a change with no such implications.

### Q7 Traceability and implementability

Can stated needs be followed into design decisions, implementation tasks, code
areas, and tests? Credit meaningful decomposition and links, not raw checkbox
count. Penalize orphan requirements, tasks that introduce unexplained scope,
and checklist items too broad to establish completion.

### Summary score policy

Keep all seven dimensions in analysis. Do not average them until pilot data
supports a coherent scale (e.g., acceptable omega and a defensible factor
structure). If a summary is needed descriptively, report the median alongside
the full profile and label it exploratory.

## 5. Implementation-link validation

The SQL script creates co-change candidates; co-change is only retrieval. Two
raters independently assign:

- **0 Rejected:** evidence contradicts the link or the PR merely archives,
  reformats, releases, or incidentally touches the package.
- **1 Possible:** timing and file overlap fit, but correspondence is generic or
  the PR bundles inseparable changes.
- **2 Probable:** title/description or diff aligns with several package tasks
  and no competing explanation is evident.
- **3 Confirmed:** explicit change/package reference, or distinctive behavioral
  and code correspondence demonstrates that this PR implements the package.

Rate four evidence fields separately before the overall judgment: explicit
title/body reference; substantive spec diff; code-to-task/requirement alignment;
and temporal ordering. Admit score 3 to the confirmatory sample. Retain score 2
only for a labeled sensitivity analysis.

If several PRs jointly implement a package, record a PR set and treat it as one
implementation episode. If one broad PR implements many packages, either show
that the focal code changes can be separated or exclude it from package-level
outcome analysis.

## 6. Outcome definition

Start observation at the merge of the final validated implementation PR. Use a
fixed 180-day window, censoring packages that lack 180 days of observable
repository history at collection time.

Primary outcome: at least one **verified corrective change** addressing a defect
in behavior introduced by, or left in, the focal implementation. Evidence must
combine later change text/diff with correspondence to focal behavior or code.

Do not count feature additions, refactoring, dependency updates, formatting,
ordinary maintenance, or later edits that merely touch the same files. Code
`yes`, `no observed correction`, or `indeterminate`; the second category is not
equivalent to defect-free software. Secondary outcomes may include count and
time to first verified correction, but only if ascertainment is sufficiently
complete.

## 7. Human-rating procedure

1. Select 10 diverse calibration packages from distinct repositories.
2. All raters score them independently and attach evidence.
3. Discuss disagreements, revise wording, and rescore a new set of 10.
4. Freeze the rubric before the main sample.
5. Double-code at least 20% of the main sample, blinded to outcome labels.
6. Use weighted Cohen's kappa for individual ordinal dimensions (or weighted
   Krippendorff's alpha with more than two raters/missing scores). Report
   confidence intervals and dimension-level disagreement; do not rely only on
   percent agreement.
7. Adjudicate only after preserving original ratings.

Quality raters should not see corrective-outcome labels. Outcome raters should
not see quality scores. Link validation precedes both.

## 8. Sampling and analysis

Begin with the deterministic 50-case pilot emitted by
`research/specmine_analysis.sql`; it takes at most one candidate per repository
to reduce domination by prolific repositories. The final sample should be drawn
from confirmed links and stratified by repository and package size/status.

Before confirmatory modeling, preregister exclusions, predictors, window,
covariates, and missing-data handling. A practical primary model is a
mixed-effects logistic regression for verified correction, with the seven
quality dimensions as predictors only if sample size supports them, repository
as a random intercept, and prespecified controls such as implementation churn,
number of changed code files, repository activity, and observation/censoring.
Avoid controlling for variables plausibly caused by specification quality.

With a small confirmed sample, prefer descriptive profiles, rank correlations,
and bootstrap intervals over an unstable multivariable model. Report the flow
from eligible packages → candidates → confirmed links → outcome-observable
cases.

## 9. Conditional review-comment study

Collect GitHub pull-request review comments through the API only after defining
the sampling frame and repository-license/ethics procedure. Required fields
include repository, PR, comment body, file path, line/side or diff hunk,
timestamps, review/thread identity, author pseudonym, and resolution when
available. Classify the file as spec or code using path and extension rules.

Primary feedback labels should be manually defined and multilabel: expected
behavior/requirements, ambiguity/clarification, missing scope, design/
architecture, correctness/bug, testing/verification, security, performance,
maintainability, style, and other. Sentiment is secondary and must not be
interpreted as review severity. Validate any automated classifier against a
held-out human-labeled set and report per-class precision, recall, and F1.

Compare matched comments within the same PR or repository where possible; this
reduces confounding by team culture. Account for multiple comments by the same
reviewer/PR. Do not substitute PR titles, commit messages, or issue text for
review comments.

## 10. Basis for the rubric

The rubric operationalizes established requirements-quality concepts—especially
ambiguity/clarity, completeness, consistency, correctness-related evidence,
traceability, understandability, and verifiability—while adapting them to a
three-document OpenSpec package. ISO/IEC/IEEE 29148:2018 describes well-formed
requirements as specific, precise, and unambiguous and defines traceability to
lower-level implementation. Montgomery et al. (2022), a systematic mapping of
105 empirical primary studies, found ambiguity, completeness, consistency, and
correctness to be the most prominent themes and cautioned that empirically
grounded definitions/evaluations remain limited. That limitation is why this
protocol requires calibration instead of presenting the rubric as a validated
instrument.

References:

- [ISO/IEC/IEEE 29148:2018](https://www.iso.org/obp/ui/#iso:std:iso-iec-ieee:29148:ed-2:v1:en),
  *Systems and software engineering—Life cycle processes—Requirements
  engineering*.
- [Montgomery, L. et al. (2022)](https://doi.org/10.1007/s00766-021-00367-z),
  “Empirical research on requirements quality: a systematic mapping study,”
  *Requirements Engineering* 27, 183–209.
