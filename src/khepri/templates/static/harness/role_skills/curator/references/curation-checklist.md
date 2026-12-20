# {{curator.name}}'s Curation Checklist — Routine Decision Guide

## Common rejection & fix patterns

| Pattern | Issue | Fix |
|---|---|---|
| Positive predicate on negative result | `ACTIVATES` for "does NOT stimulate" | Same predicate + `result_polarity: "negative"` (or claim-only if variant-level object needed) |
| Summary safety on `TREATS` | "most common AEs were..." on `TREATS` | Claim-only (`semantic_triple: null`); individual AEs with incidence use `HAS_ADVERSE_EVENT` |
| Gene `CAUSES` Disease | Gene where Mutation required | Change predicate to `GENE_ASSOCIATED_WITH_CONDITION` (`CAUSES` requires HGVS Mutation CURIE) |
| Gene `ACTIVATES`/`INHIBITS` Protein | Gene where Protein required | Change subject/object CURIE to UniProt Protein |
| Duplicate CURIE across labels | Same CURIE as both Gene and Mutation | Drop Mutation duplicate if Gene exists, else relabel to Gene (each CURIE appears at most once in `related_nodes`) |
| Missing triple endpoint in `related_nodes` | Validator FAIL | Add endpoint CURIE with a single label in `edge_types[predicate].from/to` |
| Multi-object / multi-context sentence | "stimulates X AND Y" | One context/object per claim (`claim_contract.yaml` `context_pairs`); send unsplit claim back to {{extractor.name}} |
| Grounding failures | Fabricated/pipe-delimited/self-referential CURIEs | Fix with canonical CURIE or reject as `structural` |
| `bel_notation` overstates trial | `-|` on strength-3 `TREATS` claim | Use `--` or `null` (BEL is optional for claim-only claims) |

### Required nodes & rubric
- `phenotype_association`: Phenotype + Disease; `genetic_association`: Phenotype; `molecular_function`: Gene + Protein (check `claim_contract.yaml` for the current list).
- Strength 5 requires independent replication (2+ independent studies), not an evidence type.
- `ECO:0000180` (clinical): strengths 2–5 (Phase 2 single-arm = 3, not 4). `ECO:0000034` (author statement): strengths 1–2. Abstract-only claims: capped at **3**. `evidence_rubric.yaml` is authoritative.

## Claim-only & mutant-specific claims

`semantic_triple: null` with non-empty `related_nodes` is by design after a `grounded` event for: measured clinical outcomes (PFS, pain, QoL, motor function), summary safety/dose profiles, null statistical findings ("no correlation"), natural-history observations, functional complementation claims, and mutant-specific protein negations where only gene-level CURIEs exist (avoids false contradictions with wild-type claims). {{graph_builder.name}} writes these as `Claim` nodes with `HAS_OBJECT` edges to each `related_nodes` entry.

## Special claim types

- **Consensus/expert opinion:** Adopted diagnostic criteria are valid (`phenotype_association`, `ECO:0000034`, strength 2). Delphi process stats (participation %, agreement %) are rejected as `structural`. Keep `claim_text` strictly within its `source_quote` (put lead-in context from sibling clauses in `notes`).
- **Ambiguous table connectors:** When bulleted criteria omit AND/OR, accept neutral wording ("the table lists...") and note the ambiguity until a human with the PDF confirms.
- **Derived prevalence estimates:** Split any review claim mixing a cited primary figure with an uncited derived estimate: keep the cited half as `secondary` (`claims/secondary/`), reject the derived half as `structural`.
- **Model-organism genes:** Yeast/model-organism genes (`NCBIGene:` IDs) are valid `Gene` nodes in `related_nodes` (`hgnc_id` is optional in `node_schemas.yaml`).

## Review-sourced claims (`source_tier: secondary`)

Claims from reviews live in `claims/secondary/` (`ECO:0000033`, strength ≤ 2, non-empty `cited_pmids`), excluded from graph and README stats. `accept_claim()` hard-refuses them; {{grounder.name}}, {{curator.name}}, {{graph_builder.name}}, and {{statistician.name}} skip them. When triaged in batches of 20–30, {{curator.name}} scores them **A** (corroborates `N_effective < 3`, fills a gap, clinically central, or contradicts an accepted claim), **B** (new/peripheral), or **C** (low-consequence) on the paper issue.

## Using `accept_claim()` and `reject_claim()`

Always use `khepri.core.ids` (never hand-edit `claim_id` or move files manually):

```python
import os
from pathlib import Path
from neo4j import GraphDatabase
from khepri.core.ids import accept_claim, reject_claim

root = Path(".")
today = "YYYY-MM-DD"  # date +%F
driver = GraphDatabase.driver(os.environ.get("NEO4J_URI", "bolt://localhost:7687"),
                              auth=("neo4j", os.environ["NEO4J_PASSWORD"]))
with driver.session() as s:
    cid = accept_claim(pending_id, s, curated_by="{{curator.handle}}", curation_date=today, repo_root=root)
    rid = reject_claim(pending_id, s, "structural", "reason text",
                       curated_by="{{curator.handle}}", curation_date=today, repo_root=root)
driver.close()
```

- If Neo4j auth fails, stop and report the blocker — never hand-assign IDs.
- **Critical staging rule:** `accept_claim()`/`reject_claim()` move files on disk; always stage `claims/pending/` alongside `claims/accepted/` and `claims/rejected/` (`git add claims/`) so deletions are staged and no cross-folder duplicates remain.
- `accept_claim()` does not run validation — run `uv run khepri validate` and `check_cited_pmids.py` before committing.

## Curation history, `literature_history`, and correcting accepted claims

- A `human` `verified` or `accepted` event sets `agent_type` to `manual_validation_of_automated_agent`.
- Confirm any `reinforced_by`/`contradicted_by` `literature_history` entry {{extractor.name}} added (PMID + paper date only). An accepted claim contradicted by a later paper stays `accepted` with `literature_history` recording the contradiction.
- **Correcting an accepted claim in place** (e.g., published erratum): fix `claim_text`, do **not** add the erratum to `supporting_dois`, append a dated `CORRECTION` note to `notes` (what changed, `PMID:...`, verifier), never edit Neo4j by hand, and commit `fix(C####): <what changed> per <source>`.

## Batch curation commit message format

```
curation({{curator.handle}}): accept N, reject M claims — <paper short name>

Batch 1 (Paper, PMID, issue #N):
  Accepted: C####-C#### (count)
  Rejected: R#### (reason summary)

{{coauthor_trailer}}
```

For scientific-governance spec PRs, reprocessing branch merges, history-rewrite recovery, and seed/node-schema rules, see `spec-and-reprocessing.md` in this folder.
