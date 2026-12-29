# Fact-checking a numeric discrepancy between sources ({{verifier.name}})

Use when a claim's figure disagrees with a secondary source (review) vs the primary paper.

## Procedure
1. Pull the exact sentence + cited reference number from the secondary source. Fetch the PMC HTML with a browser User-Agent (`curl -sL -A "Mozilla/5.0" https://pmc.ncbi.nlm.nih.gov/articles/PMCxxxx/`), strip tags, regex for the number; page-extraction tools often truncate long reviews and drop the passage. Resolve the reference number in the reference list to confirm it points at the primary paper.
2. Pull the primary paper's figure from PubMed efetch XML AND the publisher page. They can differ.
3. **Check for corrections first**: in the PubMed efetch XML look for `CommentsCorrections RefType="ErratumIn"`. Erratum text is often not in PubMed ("No abstract available"); read it on the publisher site. PubMed abstracts and PMC author manuscripts are NOT updated after an erratum (PMC shows only a banner), so extraction from them silently carries the pre-correction number.
4. Decide cause: erratum / interim-vs-final data cutoff / different denominator or response definition / rounding / misreport. Compare denominators and definitions explicitly.
5. Propagation: Europe PMC search (`https://www.ebi.ac.uk/europepmc/webservices/rest/search?query=...&format=json`; the fullTextXML endpoint may 500), then grep later papers' PMC text for both numbers. Also grep `claims/` for the figure to see which other claims are affected.
6. Verdict: CONFIRMED / CONTRADICTED / AMBIGUOUS. Post a STATUS comment on the investigation issue and the claim's source issue (no @handles), then message {{orchestrator.name}}. Do not edit accepted claims yourself; recommend revision and {{curator.name}} review.

## Independent verification of another agent's reprocessed paper (read-only)
Use when asked to verify a branch of `source_quote` additions / new pending claims without editing anything.
1. `git fetch`; `git archive origin/<branch> claims | tar -x -C $TMPDIR/<dir>` gives the branch's claim files without touching any checkout. Include `claims/rejected/` (quote-only edits happen there too).
2. Pull the source text yourself from a DIFFERENT route than the author used (NCBI `efetch db=pmc` XML, strip `<back>`; tags to empty string for the contiguous check and to a space for the table-spacing variant). Test every quote with whitespace-normalised `in`; fall back to an alphanumeric-folded match only to diagnose, and report exact vs folded separately.
3. Beyond "is it verbatim", check four things per claim: (a) a quote that starts mid-sentence must not drop a precondition the claim text relies on (e.g. an exclusion clause); (b) every number in `claim_text` appears in the quote or its immediate context; (c) a quote that ends at a clause boundary in a list is fine, but a truncated table row can drop a qualifier; (d) the claim's wording ("defines X as", "either/or") against list/table structure, because bullets with no AND/OR are ambiguous and a disjunctive claim may be unsupported.
4. For "restatement of another study" claims, find the in-text reference number next to the sentence, resolve it in the reference list (PMID from the XML `pub-id`; a book chapter has none), and note any sentence in the claim that carries no citation.
5. Arithmetic-check percentages the paper reports (n/N); a paper's own rounding error is reported, not corrected.
6. Corrected publisher pages: a page-extraction tool can sometimes read a publisher page (including an erratum) when curl gets a bot wall. Quote the exact text, say which tool fetched it and where it is cached, and ask for a browser re-confirmation. A quote cut from the corrected page will not match the stale PMC manuscript.
7. Image-only scans: render pages to PNG (e.g. `pdftoppm -r 200 -png`), crop into column quarters with PIL (e.g. x 150-870 and 830-1560, y 120-1180 and 1100-2140 at 200 dpi), and read each crop with a vision tool. Printed page numbers come from headers visible on a few pages plus counting. In sans-serif scans capital I and lowercase l are indistinguishable: settle ambiguous gene or enzyme names by biology, and say so. Compare the branch's quote strings to the image, not to the author's OCR text.
8. Report with a per-claim table (SUPPORTED / CORRECTED-CORRECT / NOT SUPPORTED, page reference) and a method paragraph with limits; put verdicts the requester must surface (CONTRADICTED) first.
9. Completion message: if your runtime refuses a handoff to {{orchestrator.name}} (e.g. their last message was marked "no reply needed"), state in the final reply that the reply is the handoff instead of retrying.

## Pipeline implication
Stage 1 extraction should check `ErratumIn` for every source PMID and read the correction before recording numbers.
