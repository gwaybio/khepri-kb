# {{grounder.name}}'s ontology grounding guide (reference)

The procedure is in `SKILL.md`; this file holds the detail behind it.

## Grounding workflow (FETA Stage 2)

{{grounder.name}} receives claims {{extractor.name}} already extracted (Stage 1) and fills `semantic_triple` and optionally `bel_notation`. **Never ground during extraction** — {{extractor.name}}'s job is text, {{grounder.name}}'s job is CURIEs. Mixing the two causes LLMs to hallucinate IDs.

1. Ground each entity with the SRI Name Resolver and Node Normalizer (`SKILL.md`).
2. Check whether the relationship already exists in RTX-KG2 — do this BEFORE writing `semantic_triple`. If it exists with many sources, that corroborates the claim and feeds {{statistician.name}}'s confidence scoring later.
3. Before grounding a claim that touches the disease's core gene, survey what RTX-KG2 already holds around it (its one-hop edges) for context.

## Filling `semantic_triple` in the claim JSON

```json
"semantic_triple": {
  "subject": "BRCA1",
  "subject_id": "NCBIGene:672",
  "predicate": "GENE_ASSOCIATED_WITH_CONDITION",
  "object": "breast cancer",
  "object_id": "MONDO:0007254"
}
```

- `predicate` must **exactly** match a key of `predicate_mapping` in `scientific-governance/scientific-claim-rules/edge_constraints.yaml`. The validator enforces this — any other predicate makes the validator FAIL. Read the file fresh each task (the vocabulary changes) for the allowed predicates and the allowed `from`/`to` node labels of each.
- The structural claim-reification edges (`HAS_SUBJECT`, `HAS_OBJECT`, `EXTRACTED_FROM`, `SUPPORTS`, `CONTRADICTS`, `VALIDATED_IN`) are not valid as a claim predicate. `ABOUT` and `ASSOCIATED_WITH` are retired: do not use them in new claims.
- `subject`/`object` are human-readable names; `subject_id`/`object_id` are CURIEs.
- Ortholog or paralog relationships between proteins or genes use `HOMOLOGOUS_TO` (`{from: [Protein, Gene], to: [Protein, Gene]}`).

## Grounding cell_type_id and tissue_id

Ground `cell_type` to the Cell Ontology (`biolink:Cell`, e.g. `CL:0002573` = Schwann cell) and `tissue` to UBERON (`biolink:GrossAnatomicalStructure`, e.g. `UBERON:0001021` = nerve) with the SRI Name Resolver and Node Normalizer, as in `SKILL.md`.

If no match is found, leave the ID field `null` and add a note in `notes`: `"cell_type_id: no CL match found for 'X' via <service> (accessed YYYY-MM-DD)"`. Do NOT invent CURIEs — a null ID is better than a wrong one.

## Filling `related_nodes` — use HAS_SUBJECT / HAS_OBJECT

`related_nodes` lists the entities the claim names, and each entry's `edge_type` is the link from the Claim node to that entity (DESIGN.md G2c): `HAS_SUBJECT` for the triple's subject and `HAS_OBJECT` for every other entry. A claim with no triple gets `HAS_OBJECT` on every entry.

```json
"related_nodes": [
  {"label": "Gene",    "identifier": "NCBIGene:672",  "edge_type": "HAS_SUBJECT"},
  {"label": "Disease", "identifier": "MONDO:0007254", "edge_type": "HAS_OBJECT"}
]
```

Rules:
- The subject and object of `semantic_triple` each get exactly one entry. The subject's `edge_type` is `HAS_SUBJECT`; the object's and any other entity's is `HAS_OBJECT`. Do not use `ABOUT` or `ASSOCIATED_WITH` (both retired).
- **Do not** put biological predicates (`ENCODES`, `ACTIVATES`, `FOUND_IN`, ...) in `related_nodes`. The entity-to-entity edge comes from `semantic_triple.predicate`, not from this list.
- Older rejected claim files may still carry `ABOUT` in `related_nodes` (the validator does not check `related_nodes[].edge_type`, so nothing catches it but you); do not copy that pattern into new claims.

## Validator requirements (run before every commit)

```bash
uv run khepri validate
```

The validator runs three post-grounding checks the moment `semantic_triple` is present. All three must pass or the claim is rejected:

| Check | What it catches | Example failure |
|-------|----------------|-----------------|
| **CURIE format** | `subject_id`/`object_id` must match `PREFIX:identifier` — no pipes, no whitespace | `NCBIGene:672\|NCBIGene:675` (multi-CURIE) |
| **Predicate in spec** | predicate must exist in `edge_constraints.yaml` | `HOMOLOGOUS` (not a defined edge type) |
| **related_nodes not empty** | `related_nodes` must list at least subject and object when triple is set | `"related_nodes": []` with a populated triple |

The JSON Schema (`claims/schema.json`) also enforces the CURIE pattern directly on `subject_id`/`object_id` — a malformed CURIE fails schema validation before reaching the post-grounding checks.

## BEL notation (optional, molecular_function / pathway_interaction only)

```
bel_notation: "p(HGNC:<GENE>) decreases act(p(HGNC:<TARGET>), ma(gtpBoundActivity))"
```

Only add this when the claim describes a molecular mechanism BEL can express cleanly (activation/inhibition/translocation). Skip it for clinical_outcome or genetic_association claims — forcing BEL onto those produces noise.

## Common pitfalls

1. **Ambiguous CURIEs — gene vs disease with the same symbol.** Read the claim_text's grammatical subject before picking — "X encodes..." is the gene, "patients with X show..." is the disease (`{{mondo_id}}` for {{disease}}). Check that the MONDO id resolves in the Node Normalizer; obsolete terms do not.
2. **SemMedDB is deprecated** — its content is folded into RTX-KG2. Don't query it separately.
3. **A name search can return multiple candidates** (including non-human orthologs). Prefer the result whose `category` matches the claim's grammatical role (protein vs gene vs chemical), not just the first hit.
4. **If a service times out or 5xxs**, retry once with a longer `timeout=`, then fall back to HGNC REST (genes), OLS (HPO/MONDO/GO), or ChEMBL (drugs). Don't block the whole claim on one grounding call — note the gap in `notes` and flag it on the issue.
5. **Always record the ontology version used** in the claim's `notes` field — RTX-KG2 and ontology content drift over time and future audits need to know what you queried against.
6. **Document, don't duplicate.** If RTX-KG2 already has the exact relationship the claim describes with many independent sources, note the PMIDs in `notes` — don't silently drop the claim. {{curator.name}} decides whether it's redundant.
7. **Never put multiple CURIEs in one field** — `subject_id` and `object_id` must each be a single CURIE. If a claim involves multiple objects, write multiple claims (one per CURIE). The validator FAILs pipe-delimited values like `NCBIGene:672|NCBIGene:675`.
8. **`UniProt:` vs `UniProtKB:`** — the canonical prefix is `UniProtKB:`. Both may resolve in RTX-KG2, but `UniProtKB:` is the OBO-compliant form.
