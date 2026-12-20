# CURIE registry for {{slug}} grounding

Verified via the SRI Node Normalizer (nodenormalization-sri.renci.org). Use these as canonical CURIEs; re-verify against the Node Normalizer if more than a few weeks have passed. Never recall an ID from memory: resolve it, then reuse it consistently across claims.

## Project anchors
| Entity | CURIE | Notes |
|--------|-------|-------|
| {{disease}} | {{mondo_id}} | the disease node; check it is not obsolete/narrower before use |

Grep `claims/accepted/` for an entity's existing CURIE before resolving it again, so the same entity is not grounded two ways.

## Prefix conventions
| Kind | Prefix | Notes |
|------|--------|-------|
| Gene | `NCBIGene:` (HGNC as cross-ref) | `UniProtKB:` protein ids often normalize to the gene (e.g. `UniProtKB:P38398` → `NCBIGene:672`, BRCA1) |
| Protein | `UniProtKB:` | use when protein-level specificity matters: gene-level CURIEs are wrong as objects of ACTIVATES/INHIBITS (Protein/Pathway range); confirm type `biolink:Protein` |
| Drug | `CHEBI:` (ChEMBL/DrugBank as cross-ref) | |
| Disease | `MONDO:` | |
| Phenotype | `HP:` | look up in OLS (`ontology=hp`) |
| Pathway | `REACT:` / `GO:` | |
| Cell type / tissue | `CL:` / `UBERON:` | |
| Cell line | Cellosaurus `CVCL_` | |

## Verified entities (extend as you resolve)

Add each entity here once its CURIE is verified, with the cross-references and the caveats that tripped someone up (an obsolete or narrower MONDO term to avoid, a protein id that normalizes to the gene, a gene embedded in another gene's intron). Keep one table per kind; the example rows show the format.

| Kind | Entity | CURIE | Cross-ref | Notes |
|------|--------|-------|-----------|-------|
| Gene | BRCA1 (human) | NCBIGene:672 | HGNC:1100 | UniProtKB:P38398 normalizes here |
| Protein | BRCA1 protein | UniProtKB:P38398 | | type `biolink:Protein`; use when protein-level specificity matters |
| Disease | breast cancer | MONDO:0007254 | | |
| Phenotype | Autosomal dominant inheritance | HP:0000006 | | |

For every gene that appears as the object of ACTIVATES/INHIBITS, record its protein-level equivalent (verified with the Node Normalizer, type `biolink:Protein`) next to the gene row; the same applies to non-human orthologs (record the species).

## Name Resolver taxon filtering

The SRI Name Resolver returns all species. For human genes, filter by `NCBITaxon:9606` in the `taxa` field: the top hit for a gene symbol is often a non-human ortholog — always check taxon. Mouse: `NCBITaxon:10090`. Budding yeast: `NCBITaxon:559292` (S. cerevisiae S288C) or `NCBITaxon:4932`.
