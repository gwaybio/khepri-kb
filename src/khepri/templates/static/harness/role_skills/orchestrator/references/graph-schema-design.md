# Knowledge graph schema design

## The ABOUT-edge problem

Generic `ABOUT` edges between Claim nodes and entity nodes make the graph a tagged document store, not a traversable knowledge graph. The semantic predicate (TREATS, INHIBITS, etc.) is entombed in `semantic_triple.predicate` as a string property, not graph topology. This prevents:
- Metapath queries (Drug→Gene→Disease inference paths)
- Link prediction and gap discovery
- {{statistician.name}}'s evidence aggregation across corroborating claims
- Typed traversal: "what do we know about this gene → this drug mechanistically?"

## Consensus pattern: dual encoding

Literature basis: Hetionet (Himmelstein et al. 2017), RTX-KG2 (Wood et al. 2022, PMC9520835), nanopublication model (Mons et al. 2010), arxiv:2608.15382 (causal biomedical KG in a labelled property graph, 2025), Silvello et al. IRCDL 2025 (multi-source nanopublications).

### Layer 1 — Typed direct edges between entity nodes (traversal + inference)

```cypher
(Drug: <drug>) -[:TREATS]-> (Disease: <disease>)
(Gene: BRCA1) -[:GENE_ASSOCIATED_WITH_CONDITION]-> (Disease: breast cancer)
```

- Edge type = `semantic_triple.predicate` from the claim JSON ({{grounder.name}} fills this).
- Edge properties: `claim_ids` (array). Summary values such as `first_reported` and the confidence are recomputed from the claims at build time; evidence type, strength, context and `knowledge_level` are properties of the claim, never of the edge (DESIGN.md G1, G6).
- **Coalescing rule (RTX-KG2 pattern):** when two Claims share the same `(subject_CURIE, predicate, object_CURIE, result_polarity)`, ONE typed direct edge is written and the claim ids are appended to its `claim_ids` array. Context does not affect which claims share an edge (G2). No duplicate edges; evidence accumulates on the edge.
- Predicate vocabulary: short uppercase edge labels (TREATS, INHIBITS, ACTIVATES, ENCODES, GENE_ASSOCIATED_WITH_CONDITION) PLUS a `biolink_predicate` property carrying the full Biolink URI (`biolink:treats`, `biolink:gene_associated_with_condition`, etc.) on each edge. This is the RTX-KG2 / Monarch LPG pattern — readable labels for Cypher, full interoperability via the property. Validate `semantic_triple.predicate` against the Biolink Model using `bmt.Toolkit().get_element(predicate)` (non-null = valid); the package is `bmt` in `pyproject.toml` (`biolink-model-toolkit` does not exist on PyPI).

### Layer 2 — Claim node as evidence mediator (provenance + aggregation)

```cypher
(Claim C0009) -[:HAS_SUBJECT]-> (Drug: <drug>)
(Claim C0009) -[:HAS_OBJECT]->  (Disease: <disease>)
(Drug: <drug>) -[:TREATS {claim_ids: [..., 'C0009', ...]}]-> (Disease: <disease>)   // the predicate is the summary edge's type, not a Claim property
(Claim C0009) -[:EXTRACTED_FROM]-> (Publication {pmid: <bare PMID>})
```

- **HAS_SUBJECT / HAS_OBJECT replaces ABOUT** — {{curator.name}}'s correction: `(Drug)-[:TREATS]->(Claim)` reads as "drug treats a claim", which is semantically wrong. The Claim node is the evidence container; entities hang off it via typed subject/object edges.
- The Claim node carries the claim-file fields listed under `Claim` in `node_schemas.yaml` (including `source_date`, `source_year`, the context fields and their identifiers, `reinforced_by` and `contradicted_by`; DESIGN.md G2, G5b).

### Gap discovery query pattern (requires typed edges)

```cypher
// Targets near a gene with pathway evidence but no treatment claim for the project disease
MATCH (g:Gene {id:'NCBIGene:672'})-[:REGULATES|INTERACTS_WITH*1..3]-(target)
WHERE NOT (target)<-[:TREATS]-(:Drug)-[:TREATS]->(:Disease {id:'{{mondo_id}}'})
RETURN target.id, target.name, labels(target)
ORDER BY target.degree DESC
```

This query is impossible with ABOUT edges. Typed edges are what make inference possible.

## {{statistician.name}}'s aggregation query (typed edge layer)

```cypher
MATCH (s {id: $drug})-[e:TREATS {result_polarity: 'positive'}]->(o {id: $disease})
UNWIND e.claim_ids AS cid
MATCH (c:Claim {claim_id: cid})-[:EXTRACTED_FROM]->(p:Publication)
RETURN c.claim_id, p.pmid, c.evidence_strength
```

Filter on polarity before counting support: positive and negative claims coalesce onto separate edges, so negative claims sit on `{result_polarity: 'negative'}` and are never counted as positive support (on edges built before `result_polarity` was set, filter with `WHERE coalesce(e.result_polarity, 'positive') = 'positive'`). This is a real graph query, not text parsing across claim node properties. Count independent studies (distinct source trials), not claims: several claims from one trial are one study.

## Negative results and coalescing

Polarity is part of the coalescing key (`result_polarity` in `claims/schema.json`; DESIGN.md G1): a claim asserting absence of an effect ("does not stimulate/affect/...") lands on a separate negative edge and does not read as support. An edge keyed on `(subject, predicate, object)` alone would merge a negative result into the positive evidence.

## Vocabulary governance

- **Use Biolink predicates — this is a standing decision.** Edge labels stay short uppercase (TREATS, ENCODES, INHIBITS) for Cypher readability, but each edge carries a `biolink_predicate` property with the full Biolink URI (`biolink:treats`). Rationale: (1) domain/range constraints are built into the spec; (2) `knowledge_level` semantics are pre-defined; (3) direct TRAPI query interoperability with RTX-KG2. Validate `semantic_triple.predicate` with `bmt.Toolkit().get_element(predicate)`; CI checks every `predicate_mapping` value resolves.
- **Never assert that a name exists in Biolink without running `bmt.Toolkit().get_element(name)` on it** (use the space form: `has gene product`, not `has_gene_product`). Biolink pages for two predicates do not vouch for the rest: the short names `encodes`, `inhibits`, `activates`, `targets` and the misspelled `beneficial_in_models_of` do NOT exist in Biolink, so any `predicate_mapping` value must be bmt-checked before it goes into the spec or docs. A bad value does not break traversal (labels are ours) but puts unrecognised strings in the `biolink_predicate` property, defeating the interoperability reason for adopting Biolink.
- **ABOUT is deprecated** as a primary Claim→entity edge. Hard-require typed predicates; claims without a groundable predicate stay pending until {{grounder.name}} resolves one.
- **Biolink predicate mapping.** bmt-verified as real: TREATS (`biolink:treats`, ChemicalOrDrugOrTreatment→DiseaseOrPhenotypicFeature), GENE_ASSOCIATED_WITH_CONDITION (Gene→DiseaseOrPhenotypicFeature), HAS_PHENOTYPE (`biolink:has_phenotype`), BENEFICIAL_IN_MODELS_FOR (preclinical evidence), PART_OF. HAS_SUBJECT / HAS_OBJECT are Claim reification with no Biolink equivalent. **Not real:** ENCODES, INHIBITS, ACTIVATES, TARGETS. Candidate slots that do exist: `has gene product` (Gene→gene product), `physically interacts with`, and `affects` plus qualifier slots (`object aspect qualifier`, `object direction qualifier`, `qualified predicate`) for directional effects. Do NOT use `has target` for drug→gene: its domain is disease and range gene. Qualifier values confirmed against Biolink 4.4.4: `qualified_predicate` biolink:causes, `object_aspect_qualifier` activity (57 permitted values), `object_direction_qualifier` increased|decreased (also upregulated|downregulated). Qualifiers live in `predicate_mapping` entries (a string, or an object with `biolink_predicate` plus qualifiers), NOT in claim JSON; the graph writer copies them onto the edge. Check permissible values through the enum range of the slot, not by calling `get_element` on the value string.
- **Biolink source and negation fields** (bmt 4.4.4): `primary knowledge source` (most upstream source; only one per association), `aggregator knowledge source`, `knowledge level`, `agent type`, `publications`, and a native `negated` boolean. Map `result_polarity: negative` to `negated: true` on export, and `source_tier` to primary vs aggregator.
- **Drop:** IN_DISEASE, IN_PROCESS, IN_PATHWAY (redundant with HAS_OBJECT), RELATED_TO (too vague), CAUSES_DECREASED_ACTIVITY_OF (unused).
- **Negative results:** use the `result_polarity` property on the Claim node, not a separate predicate.

## How RTX-KG2 curates (read from the 2022 paper and current README)

It is an integrator, not a claim curator: it ETLs 70 upstream databases (many curated by their own teams), maps over 1,228 source relationship types to 77 Biolink predicates, builds a canonical graph (equivalent nodes merged, then edges with the same subject, object and predicate merged), and QC is automated checks plus a human comparison of each build's node/edge counts by source/category/predicate against the previous build (investigate changes above about 3x), then a live-API test suite. Each edge carries `primary_knowledge_source`, `publications` and, for NLP-derived SemMedDB edges only, the source sentence and unscaled confidence scores. `negated` exists but is normally false; conflicts and upstream errors are tolerated and handled at reasoning time, not fixed in the build; tissue/context qualifiers were still being added. No per-claim verification happens, which is the gap this project's extraction, grounding, fact-check and curation stages fill.

## Contradiction handling

Claim-level CONTRADICTS edges (from {{verifier.name}}'s workflow) remain the primary mechanism. Dual encoding does not require entity-level DOES_NOT_TREAT edges — the rejected Claim node (biological rejection) and the CONTRADICTS relationship between Claims are sufficient and cleaner.

## Validator WARN vs FAIL for transitional retired predicates

When retiring a predicate (e.g. ASSOCIATED_WITH), mark it `transitional: true` in `retired_edges` of `edge_constraints.yaml` rather than removing it immediately. The validator produces `WARN:`-prefixed messages (not hard errors) for transitional predicates, and `validate_file` excludes WARN-prefixed messages when computing pass/fail. This lets the PR merge without breaking existing claims while {{grounder.name}} re-grounds them. Once all claims using the predicate are re-grounded, remove the `transitional: true` flag.

```yaml
retired_edges:
  ASSOCIATED_WITH:
    reason: "Split into GENE_ASSOCIATED_WITH_CONDITION / HAS_PHENOTYPE"
    retired_in: "v2.0"
    transitional: true  # validator issues WARN not FAIL until re-grounding complete
```

`validate_post_grounding` checks `retired_edges[predicate].get('transitional')` to decide WARN vs FAIL. The `WARN:` prefix convention lets callers separate warnings from errors without changing the return type.

## Schema documentation must stay in sync with edge_constraints.yaml

When retiring or adding edge types in `edge_constraints.yaml`, **also update `DESIGN.md`** (edge type table, epistemic states table) in the same PR. Stale DESIGN.md after a schema change is a documentation debt that misleads agents reading it on session start.

## Implementation status

Check `gh pr list` and the open `[DESIGN]` issues for what remains (predicate-mapping fixes, polarity partitioning) rather than trusting any paragraph for current state. A CI check that every `predicate_mapping` value resolves in bmt is what catches nonexistent predicates: a spec that says "validation uses bmt" proves nothing until something imports it.

## Key references

- Hetionet: Himmelstein DS et al. 2017, *eLife* — 24 typed edge types, metapath inference, drug repurposing
- RTX-KG2: Wood EC et al. 2022, *BMC Bioinformatics* PMC9520835 — Biolink-typed predicates, edge coalescing, 77 relationship types
- Nanopublication: Mons B et al. 2010 — assertion + provenance + publication info as named graphs
- BEL 2.0: Hoyt CR et al. 2019, *Database* — typed subject-predicate-object + citation; maps directly to our semantic_triple
- arxiv:2608.15382 (2025) — dual encoding in a labelled property graph for causal biomedical KGs
- KRAKEN (2026 preprint) — four-axis evidence scoring: confidence proxy, evidence proxy, node degree, enrichment
- AIMedGraph PMC9976745 — variant-level claim encoding with drug sensitivity annotations
