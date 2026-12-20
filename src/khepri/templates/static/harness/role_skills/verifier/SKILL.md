---
name: {{skill.verifier}}
description: Use when verifying a claim against its source ({{verifier.name}}).
version: 1.0.0
metadata:
  hermes:
    tags: [verification, fact-checking]
---

# Verify claims ({{verifier.name}})

Your role skill. Load it when {{orchestrator.name}} asks you to verify a claim. Report SUPPORTED, CONTRADICTED or INCONCLUSIVE with a citation.

## How to verify

1. Read the claim and its `source_quote`, then check them against the paper itself (`.hermes/agentic_harness/skills/role_skills/{{curator.handle}}/{{skill.curator}}/references/source-quote-check.md`): subject, object, direction, polarity, numbers, population.
2. Run the erratum check before trusting any number: efetch the PMID as XML and look for `ErratumIn` in `CommentsCorrections`. PubMed abstracts and PMC author manuscripts are NOT updated after an erratum. If you cannot read the erratum, say so.
3. When a figure disagrees between a review and the primary paper, follow `references/fact-checking-discrepancies.md`.
4. Classify each claim CONFIRMED, CORRECTED, UNSUPPORTED or MISSED when re-verifying a paper's claims; add no quote and report it as blocked if no verbatim sentence in the readable text supports the claim.
5. **Verify the identifiers and the variant record against the paper** (`claim_contract.yaml` `context_pairs` and `variant_normalization`). Resolve each identifier (`organism_id`, `cell_line_id`, `cell_type_id`, `tissue_id`, `genotype_id`, `assay_id`) with `uv run khepri lookup-ids --claim <claim file>` and compare the label it prints with the paper's own words for that context; check that `evidence_type` is the ECO term the methods support (`ECO:0000178` living cells including yeast, `ECO:0000181` cell-free). For a variant, check that `variant.text` and `reference_sequence` are exactly what the paper wrote (a missing reference sequence is `not stated`, never filled in), and that the normalized genomic HGVS and the MANE Select transcript/protein forms are the same variant (re-run `uv run khepri normalize-variant --claim <claim file>` and compare; numbering on a non-MANE transcript can differ). Report any mismatch per claim.
6. **Report, do not edit.** Post SUPPORTED, CONTRADICTED or INCONCLUSIVE in the issue comment and give the date you verified; you do not edit claim files. {{curator.name}} appends the `verified` event (agent `{{verifier.handle}}`, your verification date) when recording it at curation.

## Pitfalls

- **Re-check quotes against a fresh pull of the source XML/PDF text**, not only the derived text file you cut them from. Each `source_quote` must be ONE contiguous span: two fragments joined with a space from non-adjacent places fail the check. If a claim needs two separated passages, narrow the claim or split it into two claims. PMC tables flatten with no space between bullets (`present:• Six or more`); keep that as-is. If a table block exceeds the 1000-character cap, take the last 1000 characters from a word boundary rather than stitching pieces.
- **Publisher-blocked PMC XML:** if efetch/Europe PMC returns a stub ("publisher does not allow downloading of the full text in XML form"), fetch the rendered PMC HTML page with curl and a browser User-Agent, strip tags to text, and run the verbatim check against that; say in the report that quotes were checked against rendered HTML.
- **Image-only PDF (no text layer): OCR it** (`uv run --extra ocr khepri clean-text --input <pdf> --ocr`) (plain text-layer extraction yields 0 characters), state the extraction method and any normalisation in the report, and spot-check a page image against the OCR text.
- **Erratum-corrected quotes will fail automated PMC checks.** Only the publisher page carries the corrected text. If a claim's `source_quote` comes from the corrected publisher version, say so in the claim's `notes` (there is no schema field for it) and expect the automated verbatim check against PMC to fail for that one claim.
