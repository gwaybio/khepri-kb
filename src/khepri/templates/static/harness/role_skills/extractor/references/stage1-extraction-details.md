# Stage 1 extraction details

## Fetching text
- Default: `uv run khepri verify-paper <PMID>` then `uv run khepri fetch <PMID|DOI> -o <file>`. The manual steps below are the fallbacks when it returns no full text.
- Verify identifiers by hand: `curl "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?db=pubmed&id=<PMID>&retmode=json"` (title, DOI, PMCID in articleids). Abstract: `efetch ... rettype=abstract&retmode=text`. Find a PMID from a title/DOI with `esearch ... [title]`; DOI searches with uppercase suffix can miss.
- Full text order: (1) NCBI `efetch db=pmc&id=<numeric>&retmode=xml` — works for OA papers, but some publishers embed only the abstract (look for the XML comment "does not allow downloading of the full text"); (2) Europe PMC `fullTextXML` (can return 500); (3) the PMC article HTML with a browser User-Agent via curl, parsed with `uv run --no-project --with beautifulsoup4 --with lxml python` (body paragraphs, tables, and the `ref-list` with PubMed/DOI hrefs). Web extractors may truncate long pages.
- Save text under the profile workspace, then read it with the file reader; don't paste into prompts.
- NCBI E-utilities return HTTP 429 when calls are fired back to back: sleep 1s between calls and retry.

## The eight ECO evidence types (`claim_contract.yaml` `evidence_types`, exact ids and labels)
- `ECO:0000180` clinical study evidence (trials, cohort studies, case reports)
- `ECO:0000179` animal model system study evidence
- `ECO:0000178` in vivo assay evidence: living cells in culture, including yeast (not an animal study)
- `ECO:0000181` in vitro assay evidence: cell-free assays on purified components
- `ECO:0007672` computational evidence; `ECO:0000044` sequence similarity evidence (homology claims)
- `ECO:0000034` author statement without traceable support
- `ECO:0000033` author statement supported by traceable reference: a secondary claim only, and a secondary claim must carry it

## Strength / type mapping that passes the validator
- Check `scientific-governance/scientific-claim-rules/claim_contract.yaml`: each claim_type restricts evidence_type (e.g. `clinical_outcome` allows only `ECO:0000180`; `genetic_association` allows `ECO:0000180`, `ECO:0000181`, `ECO:0000179`; `phenotype_association` allows `ECO:0000180` and `ECO:0000034`; `ECO:0000033` is allowed on every type for secondary claims). Read it fresh; do not rely on memory.
- Gene-structure or sequence-homology findings: `molecular_function` + `ECO:0007672` (`ECO:0000044` for homology) or `ECO:0000181`, strength 3 max.
- Abstract-only: cap 3. Single-arm phase 2 with external comparator: 3, not 4 (4 needs a single well-powered clinical study, several independent cohorts or replicated preclinical work; 5 needs independent replication). Expert/Delphi consensus recommendations: `ECO:0000034`, strength 2 (the rubric allows it only at 1 and 2). Data from conference abstracts/presentations: 2. The rubric is guidance and reports a WARN, not a FAIL (`evidence_rubric.yaml` `enforcement`); `ECO:0000180` is allowed at 2 to 5.
- Do not inflate to match an issue's "expect strength N"; report why in the STATUS comment.
- Rejected claims often fail because a claim_type requires a node label in `related_nodes` (phenotype_association needs a Phenotype). When fixing: look up HPO IDs in OLS (`https://www.ebi.ac.uk/ols4/api/search?q=<term>&ontology=hp&rows=3`) — never recall IDs. The `rejected` event stays in `curation_history`; {{grounder.name}} appends a `grounded` event when re-grounding the claim.

## Review articles / consensus papers
- A claim taken from a review is a lead: `source_tier: secondary`, `evidence_type: ECO:0000033`, strength at most 2, `cited_pmids` naming the primary paper (`PMID:...`), saved in `claims/secondary/`. Follow `references/guide.md`. Also post the cited-primary-study list as an issue comment: PMID/DOI from the PMC reference links (not memory), title, claim territory, conference abstracts listed separately (no IDs), off-topic items excluded, and a suggested queue order.
- Cross-check numbers against the primary paper you already read; report discrepancies instead of choosing silently.
- Resolving a reference list to PMIDs: for PMC HTML use the `ref-list` hrefs; for PDFs, clean text first (`pdftotext` without `-layout` keeps column order; strip watermark lines), split on `N. Author` numbering, then esearch `Surname[1au] AND vol[vi] AND page[pg] AND year[dp]`, accept only if the PubMed title shares >=60% of its words with the citation, and fall back to a quoted title search for the rest. Parse the first author's SURNAME (not initials) and re-run on misses.
- Re-read each drafted claim against the source sentence before committing: attribute results to the right trial/drug.
- Note when a flagged target (e.g. a trial) is not cited because the review predates it.
- Text for paywalled PDFs supplied locally lives under `literature/paywalled_pdfs/` (gitignored; never commit).

## Reprocessing primary-paper claims for source_quote
- Find the claims: grep `source_pmid` across `claims/accepted`, `claims/pending` AND `claims/rejected`; issue counts may be stale.
- Missed claims: scan the Results section by sub-heading (response timing, status at cutoff, safety negatives, subgroup counts, 'data not shown' statements) and write each as its own pending claim; strength 3 for presented phase 2 data, 2 for n<=10, single observations or data not shown.
- Where the only sentence holding a claim's number also holds an erratum-changed number, quote a clause-boundary fragment of that sentence that omits the changed number.
