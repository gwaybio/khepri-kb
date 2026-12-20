# {{extractor.name}}'s literature guide (reference)

The workflow is in `SKILL.md`; this file holds the detail behind it.

> **OCR extra:** `uv run khepri clean-text` (PDF → markdown) requires `marker-pdf`. Install once with `uv sync --extra ocr`. Its model weights are licensed under datalab.to MODEL_LICENSE (NOT Apache 2.0) — do not redistribute them.

## Fetching papers

```bash
uv run khepri verify-paper --search "<gene> <disease> <intervention>" --max-results 10   # search PubMed
uv run khepri fetch 32187458                       # PMID: metadata JSON, tries full text automatically
uv run khepri fetch 32187458 --output paper.txt    # also save the full text
uv run khepri fetch 10.1056/NEJMoa1912735          # by DOI (preprint DOIs too)
uv run khepri clean-text --pmcid PMC<id> --output paper.md   # PMC article or local PDF (--input) to markdown
```

The JSON says `full_text_source` (`local_pdf`, `pmc`, `europe_pmc_xml`, `unpaywall_pdf`, `biorxiv` or `unavailable`); it looks in `literature/paywalled_pdfs/` first.

## Full-text availability

| Source | Access | Method |
|--------|--------|--------|
| PubMed Central (PMC) | Free for OA papers | Auto via `khepri fetch` (PMC, then Europe PMC `fullTextXML`) |
| bioRxiv / arXiv | Always free | Auto via `khepri fetch <DOI>` |
| Paywalled journals | Abstract only | the abstract in the `khepri fetch` metadata |

When full text is unavailable (`full_text_source: unavailable`):
1. Use the abstract (and any methods detail it gives)
2. Note in claim JSON: `"notes": "Full text unavailable, extracted from abstract"`
3. Assign evidence_strength conservatively (max 3 from abstract alone)
4. Say `[PAYWALL]` in your STATUS comment so the PDF can be requested; supplied PDFs go under `literature/paywalled_pdfs/` (gitignored)

## Paper types: primary research vs review articles

Every `[{{extractor.tag}}] Read:` issue says which type the paper is. They are handled differently.

| Type | What {{extractor.name}} does | What {{extractor.name}} does NOT do |
|------|----------------|-----------------------|
| **Primary research** (trial, cohort, case series, lab study, original data) | Extract falsifiable claims (workflow in `SKILL.md`) | |
| **Review / guideline / meta-analysis of other studies** | Extract claims as leads: `source_tier: secondary`, `evidence_type: ECO:0000033`, strength at most 2, `cited_pmids` naming the primary paper (`PMID:...`), saved in `claims/secondary/`, to be fact-checked against that paper later. Also list the primary papers it cites, with resolved PMIDs and DOIs, in a STATUS comment so they can be queued (`uv run khepri queue queue-cited`). | Accept or ground them: acceptance refuses a secondary claim, and {{grounder.name}} does not ground it. |

Why: a review restates other people's findings. A claim extracted from it is second-hand and must not count as independent support, so it is held as a lead and {{curator.name}} confirms it once the primary paper is read. The primary papers the review cites are where accepted claims come from. If a primary paper is paywalled, say so in the catalogue; do not fall back to the review's summary of it.

If you cannot tell which type a paper is, ask {{orchestrator.name}} before extracting.

## What counts as a claim

**Yes:** a declarative, standalone, falsifiable statement with a measured or stated result:
- "Drug X reduces tumor volume by ≥20% in pediatric patients with {{disease_short}}" (clinical_outcome, strength 4)
- "Gene-deficient cells show elevated pathway activity compared to controls" (molecular_function, strength 3)

**No:**
- "{{disease_short}} is an interesting disease" (not falsifiable)
- "Drug X may help some patients" (too vague)
- "See Figure 3" (not standalone)
- How a consensus was reached rather than what it concluded: Delphi participation rates, agreement percentages, panel sizes, survey response counts. These describe the process, not biology, and the graph has no node or edge type for them; they get rejected as `structural`. Extract what the panel adopted, not how it voted. If a "not adopted" outcome matters biologically, note it in the claim about the adopted criterion.

## Evidence strength quick guide

| Strength | Assign when |
|----------|-------------|
| 5 | Independent replication (two or more independent studies show the same result); not decided by evidence type |
| 4 | Phase 3 RCT, replicated across labs |
| 3 | Phase 2, validated animal model |
| 2 | Phase 1, single study, in vitro only |
| 1 | Expert opinion, hypothesis, your inference |

When in doubt, go lower. {{curator.name}} will upgrade if warranted.

## Context fields (DESIGN.md A5)

The claim records the context in which it was demonstrated. {{extractor.name}} fills the text fields at extraction, **as the paper gives them**; {{grounder.name}} grounds the identifier fields at Stage 2 and {{verifier.name}} checks them at verification.

| Field | Who fills | Format |
|-------|-----------|--------|
| `organism` | {{extractor.name}} | free text as in the paper: `"human"`, `"mouse"`, `"Saccharomyces cerevisiae"` (not `in_vitro`: that is the system, not an organism) |
| `cell_line` | {{extractor.name}} | free text: the line name as written |
| `cell_type` | {{extractor.name}} | free text: `"astrocyte"`, `"mast cell"` |
| `tissue` | {{extractor.name}} | free text: `"peripheral nerve"`, `"skin"` |
| `genotype` | {{extractor.name}} | free text, animal models: the genotype string as written |
| `construct` | {{extractor.name}} | free text: the mutant or engineered construct as written |
| `assay` | {{extractor.name}} | free text: the assay as written |
| `variant` | {{extractor.name}} (`text`, `reference_sequence`), {{grounder.name}} (the rest) | the variant exactly as written; the reference sequence as written with its version, or `not stated` (never filled in) |
| `organism_id`, `cell_line_id`, `cell_type_id`, `tissue_id`, `genotype_id`, `assay_id` | {{grounder.name}} | NCBITaxon, Cellosaurus `CVCL_`, Cell Ontology `CL:`, UBERON, MGI allele, OBI |

Fill what you can from the abstract and methods. One value per field and one context per claim: split a sentence that covers two contexts into two claims that share the verbatim quote. Leave the identifier fields and the variant's normalized parts empty: {{grounder.name}} fills them.

## source_quote — the paper's own words (REQUIRED)

The validator **enforces** it: a claim extracted on or after the date in `claim_contract.yaml` (`source_quote.required_from`) **fails** if `source_quote` is missing, null or empty. Older claims only get a `WARN` and are not being backfilled.

```json
{
  "claim_text": "<your standalone, falsifiable statement>",
  "source_quote": "<the sentence copied from the paper, character for character>"
}
```

What else the validator checks, and what it cannot:
- At least 20 characters (at most 1000, from the schema).
- It must **differ from `claim_text`**. `claim_text` is your cleaned-up statement; the quote is the paper's wording. Identical text (ignoring case, spacing and a final period) fails.
- Two sentences are fine only if they are adjacent in the paper. No `...` or `[...]`, and do not drop words from inside a sentence.
- Abstract-only papers: quote the abstract sentence.
- If you cannot find a sentence that supports the claim, the claim is your inference rather than the paper's: do not write it.
- The validator **cannot see the paper**, so it does not check that the quote really occurs in it. Check that yourself before writing the file:

```python
import re
norm = lambda s: re.sub(r"\s+", " ", s).strip()
assert norm(claim["source_quote"]) in norm(paper_text), "source_quote is not verbatim"
```

If this fails on text that looks identical, the PDF extraction changed a ligature, hyphen or line break: copy from the cleaned text, not from the PDF viewer.

## source_date — ISO publication date

Populate `source_date` (YYYY-MM-DD, required) from the PubMed record alongside `source_year`; the source is written as `PMID:`. Take them from the `khepri fetch <PMID>` metadata JSON:

```
"source_pmid": "PMID:<pmid>"
"source_year": <year>          # e.g. 2020
"source_date": "<pubdate>"     # e.g. "2020-03-11" (pubdate is null if PubMed has no month/day)
```

`source_date` enables point-in-time graph queries ("knowledge graph as of 1995"). If PubMed returns only a year with no month/day, `pubdate` is null and `source_year` is sufficient.
