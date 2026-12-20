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

## Name Resolver taxon filtering

The SRI Name Resolver returns all species. For human genes, filter by `NCBITaxon:9606` in the `taxa` field: the top hit for a gene symbol is often a non-human ortholog — always check taxon. Mouse: `NCBITaxon:10090`. Budding yeast: `NCBITaxon:559292` (S. cerevisiae S288C) or `NCBITaxon:4932`.
