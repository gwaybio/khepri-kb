---
name: {{skill.grounder}}
description: Use when grounding {{disease_short}} claim entities to CURIEs ({{grounder.name}}).
version: 1.1.0
tags: [{{disease_short}}, ontology, RTX-KG2, grounding]
---

# Ground claims ({{grounder.name}})

Your role skill. Load before grounding claims. Extraction is {{extractor.name}}'s job; judging biology is {{curator.name}}'s. Skip `source_tier: secondary` claims.

## Stage 2 — Ground

1. **Resolve CURIEs via SRI Name Resolver + Node Normalizer:**
   ```python
   import requests
   cands = requests.post("https://name-resolution-sri.renci.org/lookup",
       params={"string": "BRCA1", "offset": 0, "limit": 5, "biolink_type": "biolink:Gene"}, timeout=30).json()
   norm = requests.post("https://nodenormalization-sri.renci.org/get_normalized_nodes",
       json={"curies": ["NCBIGene:672"]}, timeout=30).json()
   ```
   Always filter Name Resolver by taxon (`NCBITaxon:9606` for human) — non-human orthologs often rank first. Disambiguate using `claim_text` (e.g. a gene symbol that is also a disease name: the gene is an `NCBIGene:` id, the disease is `{{mondo_id}}`; check obsolete/narrower MONDO terms do not win). Document grounding source/versions and date in `notes` (or in your STATUS comment if asked not to edit `notes`).
2. **Check RTX-KG2 for existing edges** (one-hop query between the subject and object CURIEs on its TRAPI endpoint): note `n_sources` and PMIDs in `notes` for {{statistician.name}}.
3. **Fill `semantic_triple`:** Read `scientific-governance/scientific-claim-rules/edge_constraints.yaml` on `main` (`predicate_mapping` is authoritative) and match both evidence level and domain/range:
   - Drug → Disease: `TREATS` (clinical) or `BENEFICIAL_IN_MODELS_OF` (preclinical). Individual AE with incidence: `HAS_ADVERSE_EVENT`.
   - Gene/Mutation → Disease/Phenotype: `GENE_ASSOCIATED_WITH_CONDITION` (never Gene `CAUSES` Disease — `CAUSES` requires Mutation; `ACTIVATES`/`INHIBITS` require Protein, not Gene). Disease → Phenotype: `HAS_PHENOTYPE`. Flip Disease → Gene to Gene → Disease.
   - **Claim-only (`semantic_triple: null`, DESIGN.md A7):** Use for measured clinical outcomes (PFS, pain, QoL, motor function), summary safety/dose profiles, null statistical findings ("no correlation"), natural-history observations, generic drug classes ("a MEK inhibitor"), or mutant-specific protein negations where only gene-level CURIEs exist. List all named entities in non-empty `related_nodes`.
   - **Negative directional results:** Keep the same predicate and set `result_polarity: "negative"` (never flip `ACTIVATES` to `INHIBITS`) only when the object has the right granularity.
   - Re-verify any pre-populated Stage 1 triples; flag unsplit multi-object/multi-context claims for {{extractor.name}}.
4. **Fill `related_nodes`:** Triple subject gets `"edge_type": "HAS_SUBJECT"`, all other entries `"HAS_OBJECT"`; claim-only claims use `"HAS_OBJECT"` for all entries. Every triple endpoint CURIE must appear in `related_nodes` with a single label matching the predicate's `from`/`to` (never duplicate a CURIE across labels, e.g. Gene + Mutation).
5. **Ground context IDs (DESIGN.md A5):** Populate `organism_id` (NCBITaxon), `cell_line_id` (Cellosaurus `CVCL_...`), `cell_type_id` (CL), `tissue_id` (UBERON), `genotype_id` (MGI allele; keep zygosity/Cre in text), and optional `assay_id` (OBI). Verify them with `uv run khepri lookup-ids --claim <claim file>` (prints each source's label; exit 1 on an unknown, obsolete or malformed ID, or an ECO label that differs from the contract) and compare each label to the claim's text. Leave null rather than guess (e.g. tumor identity belongs in MONDO, not CL/UBERON; primary cultures/xenografts lack Cellosaurus IDs).
6. **Normalize variants:** Run `uv run khepri normalize-variant --claim <claim file>` (VariantValidator; refuses a variant with no reference sequence or a protein-only form, exit 1 with the reason) and copy the genomic RefSeq (`NC_`) plus MANE Select transcript/protein (`NM_`/`NP_`), tool, version, and date into `variant`. Never alter {{extractor.name}}'s `text` or `reference_sequence` or guess a missing reference sequence (MANE can differ from the transcript a paper used: never map coordinates silently).
7. **Check `evidence_type`, optional `bel_notation`, and rubric:** Confirm the ECO ID and label against `claim_contract.yaml`. Fix mechanical rubric/structural defects yourself (abstract-only cap ≤ 3; strength 5 requires independent replication) instead of bouncing back.
8. **Record `grounded` event, validate, commit, push, report:**
   - Append `{"event": "grounded", "date": "<date +%F>", "agent": "{{grounder.handle}}"}` to `curation_history` (when re-grounding a rejected claim, keep the `rejected` event and reset `status: "pending"`).
   - Edit only assigned claim IDs. For accepted claims with hand-formatted arrays, use targeted text edits rather than `json.dumps` reflow, and check `git diff`.
   - Run `uv run khepri validate` (0 failures), commit in your worktree (`ontology({{grounder.handle}}): ground <claim_id>`, trailer `{{coauthor_trailer}}`), push with explicit refspec, post `[{{grounder.tag}}] STATUS:` on the issue (zero `@` handles) listing per-claim triples/null reasons + commit SHA + validator output, and notify {{orchestrator.name}}.

## Pitfalls

- **Proposing new Biolink predicates:** Verify with `from bmt import Toolkit; t = Toolkit(); t.get_element(name)` and check permissible qualifier values before recommending a spec PR (spec files are PR-only).
- **Do mechanical fixes yourself** instead of round-tripping structural fixes through {{orchestrator.name}}.

## On-demand references
Load only when needed: `references/curie-registry.md` (verified CURIE conventions and the project registry), `references/guide.md` (extended grounding guide). Domain/range and polarity patterns are also in {{curator.name}}'s role skill `{{skill.curator}}`.
