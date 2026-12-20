# Knowledge graph schema design

## The ABOUT-edge problem

Generic `ABOUT` edges between Claim nodes and entity nodes make the graph a tagged document store, not a traversable knowledge graph. The semantic predicate (TREATS, INHIBITS, etc.) is entombed in `semantic_triple.predicate` as a string property, not graph topology. This prevents metapath queries (Drug→Gene→Disease inference paths), link prediction and gap discovery, {{statistician.name}}'s evidence aggregation across corroborating claims, and typed traversal.

## Consensus pattern: dual encoding

Literature basis: Hetionet (Himmelstein et al. 2017), RTX-KG2 (Wood et al. 2022, PMC9520835), nanopublication model (Mons et al. 2010), BEL 2.0 (Hoyt et al. 2019).

### Layer 1 — Typed direct edges between entity nodes (traversal + inference)

```cypher
(Drug)-[:TREATS]->(Disease)
(Gene)-[:GENE_ASSOCIATED_WITH_CONDITION]->(Disease)
```

- Edge type = `semantic_triple.predicate` from the claim JSON ({{grounder.name}} fills this).
- Edge properties: `claim_ids` (array). Summary values such as `first_reported` and the confidence are recomputed from the claims at build time; evidence type, strength, context and `knowledge_level` are properties of the claim, never of the edge.
- **Coalescing rule (RTX-KG2 pattern):** claims sharing `(subject_CURIE, predicate, object_CURIE, result_polarity)` share ONE typed direct edge; claim ids are appended to its `claim_ids`. Context does not affect which claims share an edge. No duplicate edges; evidence accumulates on the edge.
- Predicate vocabulary: short uppercase Neo4j edge labels PLUS a `biolink_predicate` property carrying the full Biolink URI (`biolink:treats`) on each edge (RTX-KG2 / Monarch LPG pattern: readable labels for Cypher, interoperability via the property).

### Layer 2 — Claim node as evidence mediator (provenance + aggregation)

```cypher
(Claim C0009)-[:HAS_SUBJECT]->(Drug)
(Claim C0009)-[:HAS_OBJECT]->(Disease)
(Drug)-[:TREATS {claim_ids: [..., 'C0009', ...]}]->(Disease)   // the predicate is the summary edge's type, not a Claim property
(Claim C0009)-[:EXTRACTED_FROM]->(Publication {pmid: <bare PMID>})
```

- **HAS_SUBJECT / HAS_OBJECT replace ABOUT:** `(Drug)-[:TREATS]->(Claim)` would read as "drug treats a claim". The Claim node is the evidence container; entities hang off it via typed subject/object edges.
- The Claim node carries the claim-file fields listed under `Claim` in `node_schemas.yaml`.

### Gap discovery query pattern (requires typed edges)

```cypher
// Targets near a gene with pathway evidence but no treatment claim for the project disease
MATCH (g:Gene {id:'NCBIGene:672'})-[:REGULATES|INTERACTS_WITH*1..3]-(target)
WHERE NOT (target)<-[:TREATS]-(:Drug)-[:TREATS]->(:Disease {id:'{{mondo_id}}'})
RETURN target.id, target.name, labels(target)
```

## {{statistician.name}}'s aggregation query (typed edge layer)

```cypher
MATCH (s {id: $drug})-[e:TREATS {result_polarity: 'positive'}]->(o {id: $disease})
UNWIND e.claim_ids AS cid
MATCH (c:Claim {claim_id: cid})-[:EXTRACTED_FROM]->(p:Publication)
RETURN c.claim_id, p.pmid, c.evidence_strength
```

Filter on polarity before counting support: positive and negative claims coalesce onto separate edges, so a claim asserting absence of an effect lands on `{result_polarity: 'negative'}` and is never counted as support. Count independent studies (distinct source trials), not claims: several claims from one trial are one study.

## Vocabulary governance

- **Use Biolink predicates (standing decision).** Rationale: domain/range constraints are built into the spec; `knowledge_level` semantics are pre-defined; direct TRAPI interoperability with RTX-KG2. Validate `semantic_triple.predicate` with `bmt.Toolkit().get_element(predicate)` (non-null = valid); CI checks every `predicate_mapping` value resolves.
- **Never assert that a name exists in Biolink without running `bmt.Toolkit().get_element(name)`** (use the space form: `has gene product`, not `has_gene_product`). Biolink pages for two predicates do not vouch for the rest. A bad value does not break traversal (labels are ours) but puts unrecognised strings in `biolink_predicate`, defeating the reason for adopting Biolink.
- Real Biolink predicates (bmt-verified): `treats` (ChemicalOrDrugOrTreatment→DiseaseOrPhenotypicFeature), `gene associated with condition`, `has phenotype`, `beneficial in models for` (preclinical evidence), `part of`, `has gene product`, `physically interacts with`, and `affects` plus qualifier slots (`object aspect qualifier`, `object direction qualifier`, `qualified predicate`) for directional effects. **Not real:** `encodes`, `inhibits`, `activates`, `targets`. Do NOT use `has target` for drug→gene: its domain is disease and range gene. HAS_SUBJECT / HAS_OBJECT are claim reification with no Biolink equivalent.
- Qualifiers live in `predicate_mapping` entries (a string, or an object with `biolink_predicate` plus qualifiers), NOT in claim JSON; the graph writer copies them onto the edge. Check permissible qualifier values through the enum range of the slot, not by calling `get_element` on the value string.
- **Biolink source and negation fields:** `primary knowledge source` (one per association), `aggregator knowledge source`, `knowledge level`, `agent type`, `publications`, and a native `negated` boolean. Map `result_polarity: negative` to `negated: true` on export, and `source_tier` to primary vs aggregator.
- **ABOUT is deprecated** as a Claim→entity edge. Hard-require typed predicates; claims without a groundable predicate stay pending until {{grounder.name}} resolves one. Avoid vague or redundant edges (RELATED_TO, IN_PATHWAY-style edges redundant with HAS_OBJECT).
- **Negative results:** use the `result_polarity` property, not a separate predicate.

## How RTX-KG2 curates (and the gap this project fills)

It is an integrator, not a claim curator: it ETLs ~70 upstream databases, maps >1,000 source relationship types to Biolink predicates, merges equivalent nodes then edges with the same subject, object and predicate, and QCs by automated checks plus a human comparison of each build's node/edge counts by source/category/predicate against the previous build (investigate changes above ~3x). Each edge carries `primary_knowledge_source` and `publications`; conflicts are tolerated and handled at reasoning time. No per-claim verification happens, which is the gap this project's extraction, grounding, fact-check and curation stages fill.

## Contradiction handling

Claim-level CONTRADICTS edges (from {{verifier.name}}'s workflow) are the primary mechanism. No entity-level DOES_NOT_TREAT edges: the rejected Claim (biological rejection) and CONTRADICTS between Claims suffice.

## Validator WARN vs FAIL for transitional retired predicates

When retiring a predicate, mark it `transitional: true` under `retired_edges` in `edge_constraints.yaml` rather than removing it. The validator emits `WARN:`-prefixed messages (excluded from pass/fail) for transitional predicates, so the PR merges without breaking existing claims while {{grounder.name}} re-grounds them. Once all are re-grounded, remove the flag.

```yaml
retired_edges:
  ASSOCIATED_WITH:
    reason: "Split into GENE_ASSOCIATED_WITH_CONDITION / HAS_PHENOTYPE"
    retired_in: "v2.0"
    transitional: true  # validator issues WARN not FAIL until re-grounding complete
```

## Keep schema docs in sync

When retiring or adding edge types in `edge_constraints.yaml`, also update `DESIGN.md` (edge type table, epistemic states table) in the same PR. Stale DESIGN.md misleads agents reading it on session start.
