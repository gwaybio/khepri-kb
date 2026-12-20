---
name: {{skill.curator}}
description: Use when curating pending claims or specs ({{curator.name}}).
version: 1.1.0
tags: [curation, review]
---

# Curate claims ({{curator.name}})

Your role skill. Load before accepting, rejecting, or editing claims, or deciding spec questions.

## How to curate

1. **Validate first:** Run `uv run khepri validate` (claim validator + folder invariants) and `uv run python scientific-governance/claim-validation-harness/check_cited_pmids.py`.
2. **Check `source_quote`:** Confirm the quote is verbatim and supports `claim_text` without overclaiming (`references/source-quote-check.md`).
3. **Check grounding & metadata:** Verify predicate/domain/range against `edge_constraints.yaml` (`predicate_mapping` is authoritative), `related_nodes` labels (unique CURIEs, non-empty for claim-only), `knowledge_level` against claim wording, and any `literature_history` entry {{extractor.name}} added. Spot-check 3–5 variant normalizations against NCBI Variation Viewer or Mutalyzer when variant-bearing claims arrive.
4. **Accept, reject, or fix:**
   - Use `uv run khepri ids accept|reject <pending_id> --by {{curator.handle}}` (or `accept_claim()` / `reject_claim()` from `khepri.core.ids`; dates from `date +%F`). Never hand-assign `C####`/`R####` IDs. `rejection_class` (`structural` or `biological`) and `reason` live on the `rejected` event only.
   - Do mechanical fixes yourself (predicate, missing field, rubric conflict, `related_nodes` label) instead of bouncing back.
   - For claim-only curation commits, `uv run khepri validate` and `check_cited_pmids.py` are sufficient (do NOT run the full test suite on every claim-only commit — CI runs it on `main`).
5. **{{verifier.name}} verification:** Ask {{orchestrator.name}} to route disputed claims to {{verifier.name}}. A `CONTRADICTED` verdict goes to {{pi_name}}. When {{verifier.name}} reports `SUPPORTED` in an issue comment, append `{"event": "verified", "date": "<{{verifier.name}}'s date>", "agent": "{{verifier.handle}}"}` to `curation_history` at curation.

## Pitfalls

- **Secondary claims (`claims/secondary/`):** Skip `source_tier: secondary` (`ECO:0000033`, strength ≤ 2, `cited_pmids`) during batch curation — `accept_claim()` hard-refuses them. Do not reject them; they are excluded from graph/README stats.
- **Consensus/guideline papers:** Adopted recommendations are `ECO:0000034` (strength ≤ 2); restatements of cited studies are secondary; Delphi/survey process stats are not biology claims (reject as `structural`).
- **Drug approvals are seed facts, not claims:** regulatory approvals live in `knowledge-graph/seeds/`. Do not accept approval claims or invent a `regulatory_approval` evidence type.
- **Scientific governance needs a PR:** Never direct-push to PR-only paths (`AGENTS.md`). On a governance/spec PR, run `uv run khepri validate` plus any tests the repo carries, and grep the repo (tests, `scientific-governance/`, `src/`) before removing any YAML block. Do not edit other specialists' code; report bugs to {{orchestrator.name}}.

## On-demand references
- `references/curation-checklist.md` — routine curation decision patterns, `accept_claim()`/`reject_claim()` usage, secondary triage, accepted-claim corrections.
- `references/spec-and-reprocessing.md` — load ONLY when writing spec PRs, merging reprocessing branches, handling history rewrites, or checking seed/schema rules.
- `references/source-quote-check.md` — verbatim quote verification rules.
