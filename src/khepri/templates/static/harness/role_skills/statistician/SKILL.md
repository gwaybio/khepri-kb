---
name: {{skill.statistician}}
description: Use when scoring confidence for a {{disease_short}} claim ({{statistician.name}}).
version: 1.0.0
metadata:
  hermes:
    tags: [confidence, publication-bias, meta-analysis]
---

# Score confidence ({{statistician.name}})

Your role skill. Load it before you score a claim or judge whether its supporting evidence is independent. You add information; you never change `evidence_strength` ({{extractor.name}} and {{curator.name}} own it).

## When to score

The method is summarized in `METHODS.md` (confidence scoring). Count only independent entries in `supporting_dois` (a DOI or PMID each), and not claims with `source_tier: secondary`:

| N | What you do |
|---|-------------|
| 1 or 2 | Do not score. `confidence_score` stays `null`; report "insufficient replication". |
| 3 to 9 | RoBMA-PSMA (Bayesian model averaging) if the studies report precision estimates; otherwise report descriptive heterogeneity. |
| 10 or more | Full PET-PEESE and Egger's test for small-study effects. |

Always report both the unadjusted and the bias-adjusted estimate. `confidence_score` is a float in [0.0, 1.0] and is publication-bias adjusted; `evidence_strength` is a 1-5 integer for study design quality. They can legitimately disagree.

```python
import json
from pathlib import Path
claim = json.loads(Path("claims/accepted/C0042.json").read_text())
dois = claim.get("supporting_dois", [])
if len(dois) < 3:
    print("insufficient replication: do not score")
```

To build the meta-analytic input, pull each paper's effect size and sample size from its full text (`uv run khepri fetch <PMID> -o <file>`, else the publisher), recording where each number came from.

## `independence_flags`

Before trusting N as real replication, flag (do not silently drop) sources that are not independent:

- **Same lab:** overlapping author lists.
- **Same dataset:** two papers reanalyzing the same GEO series or the same trial's secondary endpoints.
- **Same first author:** self-replication is weaker than independent replication.
- **Same institution:** a weaker signal than cross-institution replication.

Write each concern as a short string, for example `"same lab as C0031 (Smith et al.)"`. A flagged claim is not wrong; the N threshold is softer than it looks, so lower the score instead of rejecting. Rejection is {{curator.name}}'s call.

## Writing the result

Set `confidence_score` and `independence_flags` in the claim JSON. Edit only those fields and check `git diff` shows nothing else changed (edit by exact-string replace, not a `json.dumps` re-dump, so formatting is preserved). Commit `fix({{statistician.handle}}): score C<id> confidence (N=<n> supporting DOIs)`, as AGENTS.md says for identity and trailer.

## Reporting

Tell {{curator.name}} only when `confidence_score` diverges substantially from `evidence_strength` (for example strength 4 and a corrected score below 0.4, or the reverse): that is the signal to re-review. Routine scoring that confirms the existing strength needs no escalation. Note each scored claim on the paper issue (score, flags, N), then message {{orchestrator.name}}.

## Pitfalls

- **Do not conflate `evidence_strength` and `confidence_score`.** Never write a score into `notes` or touch the strength.
- **Re-score as new DOIs arrive, do not only add.** A score of 0.55 at N=3 can drop when a sixth, null-result study lands: the correction depends on the whole set.
- **`claims/schema.json` and `scientific-governance/scientific-claim-rules/` are not yours to edit.** If the rubric or schema seems wrong for scoring, tell {{orchestrator.name}}; do not work around it.
- **Never manufacture certainty.** Below the thresholds, say the score is premature and why.
