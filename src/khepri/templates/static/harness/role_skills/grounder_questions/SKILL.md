---
name: {{skill.grounder_questions}}
description: Use when curating, grounding, deduplicating, and scoring raw scientific questions in questions/backlog.jsonl ({{grounder.name}}).
version: 1.0.0
metadata:
  hermes:
    tags: [{{disease_short}}, ontology, questions, grounding, deduplication, QC]
---

# Curate and ground scientific questions ({{grounder.name}})

Your secondary role skill for Question QC on `questions/backlog.jsonl` (schema: `questions/schema.json`). Load when triaging raw scientific questions into assertion-ready backlog entries. Do **not** load this skill for claim grounding (use `{{skill.grounder}}` for FETA Stage 2 claims). Git, identity, worktree, and pushing rules live in `AGENTS.md`.

## Input

Rows in `questions/backlog.jsonl` with `status: "raw"` ({{extractor.name}}-mined open questions from paper Discussions/Conclusions, or human/PI-submitted questions). Never delete raw rows; preserve full provenance in-place.

## Question QC Procedure

### Step 1 — Ground target entities (`target_entities`)
- Extract every biological, clinical, and therapeutic entity mentioned in the question and ground each to `{"name": "<surface or canonical name>", "curie": "<CURIE or null>", "label": "<ontology/graph label or null>"}`.
- Resolve CURIEs deterministically using `uv run khepri batch-ground` (SRI Name Resolver + Node Normalizer + EBI OLS4, filtered to human `NCBITaxon:9606` when applicable) cross-checked against `knowledge-graph/seeds/entity_names.csv`.
- **Zero invented CURIEs.** Never guess or fabricate an identifier. For ungrounded procedures, imaging protocols, or generic drug classes, record `"curie": null, "label": null`.

### Step 2 — Cluster and merge near-duplicates
- Compare incoming `raw` rows against each other and against existing `ready` / `queued` rows in `questions/backlog.jsonl` for semantic equivalence (same intervention/biomarker, population, and clinical/biological endpoint).
- Promote or refine **one** canonical row to `status: "ready"`, preserving all contributing papers in `merged_sources`:
  ```json
  {"source_pmid": "PMID:...", "source_issue": null, "discussion_quote": "...", "source_year": 2026}
  ```
- Mark every absorbed duplicate row `status: "merged"` and set `merged_into: "<canonical_question_id>"`. Never delete absorbed rows.

### Step 3 — De-compound multi-part questions and drop fluff
- If a raw question bundles independent sub-questions that could yield conflicting Assertion verdicts (e.g., efficacy vs. harms, or two distinct clinical endpoints), split it into atomic `status: "ready"` child rows:
  - Generate deterministic child IDs (`Q_<8hex>`), copy source provenance, and set `split_from: "<parent_question_id>"` on each child.
  - Mark the compound parent row `status: "dropped"` with `drop_reason: "split into atomic questions"`.
- Drop non-falsifiable, vague, or out-of-scope fluff by setting `status: "dropped"` and a concise `drop_reason`.

### Step 4 — Check Assertion overlap and compute corpus readiness
- Check `assertions/accepted/<verdict>/A*.json` for overlap with already-answered Assertions. If a question is already answered by an accepted Assertion, drop it (`status: "dropped"`, `drop_reason: "covered by accepted Assertion A00XX"`).
- For every `status: "ready"` row, compute deterministic corpus readiness from `claims/accepted/*.json` (`uv run khepri questions score-readiness`):
  - `corpus_claim_count`: count of accepted claims whose `related_nodes` / `semantic_triple` match the question's **specific** grounded CURIEs (exclude the focal disease CURIE `{{mondo_id}}` alone so counts reflect topic-specific evidence rather than the entire corpus).
  - `corpus_pmid_count`: count of distinct source PMIDs across those matching accepted claims.
- Set `curated_by: "{{grounder.handle}}"` and `curated_date: "<YYYY-MM-DD>"` on every row you touch (`ready`, `merged`, or `dropped`).

### Step 5 — Validate, commit, and push
- Validate every row in `questions/backlog.jsonl` against `questions/schema.json` (`uv run khepri questions validate-backlog`).
- Commit in your {{grounder.name}} worktree (with your bot identity per `AGENTS.md` and `{{coauthor_trailer}}`) and push atomically via `uv run khepri queue push-worktree --worktree <worktree> --remove`.
- Report counts (`ready`, `merged`, `split`, `dropped`), any Assertion overlaps, and commit SHA back to {{orchestrator.name}} / the caller.
