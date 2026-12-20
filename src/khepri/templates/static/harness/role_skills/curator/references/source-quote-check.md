# Checking a claim against its source_quote (curation step)

For {{curator.name}} when curating and {{verifier.name}} when fact-checking. `source_quote` lets you check a claim
against the paper's own words without re-reading the paper. The validator only checks that a
quote exists, is 20 to 1000 characters, and is not a copy of `claim_text`. **Whether the quote
is verbatim and whether it supports the claim is a human judgement made here.**

Do this for every claim extracted on or after `source_quote.required_from` in
`claim_contract.yaml`. Older claims have no quote (the validator WARNs); do not reject them for
that, and do not ask {{extractor.name}} to backfill them as part of curation.

## Steps

1. Read `claim_text` and `source_quote` side by side.
2. **Does the quote support the claim as stated?** Check subject, object, direction (increases
   vs decreases), polarity (does vs does NOT), and any number or population.
3. **Is the claim stronger than the quote?** Hedged wording in the paper ("may", "suggests",
   "associated with") must not become a causal or definitive `claim_text`, and the
   `evidence_strength` must not exceed what the quote supports.
4. **Is the quote the paper's wording?** It should read like the paper, not like {{extractor.name}}'s summary.
   Spot-check a distinctive phrase against the paper text (PMC, Europe PMC, or the
   extracted full text). A quote that is a paraphrase, is stitched from distant sentences
   with `...`, or has words removed from inside a sentence is a mismatch.
5. **Is it the right paper?** The quote must come from the paper in `source_pmid` / `source_doi`,
   not from a paper that it cites (a common slip when text is copied from an introduction).

## Outcomes

| Finding | Action |
|---------|--------|
| Quote supports the claim | Continue curation as normal |
| Claim overstates the quote | Reject or ask {{extractor.name}} to restate the claim and strength; do not fix the quote to fit |
| Quote is a paraphrase, stitched, or from a cited paper | Reject (`rejected` event, `rejection_class: structural`, reason on that event); {{extractor.name}} re-extracts |
| Quote does not mention the claim's entities at all | Reject with `rejection_class: structural` on the `rejected` event |
| Quote is fine but the biology is wrong | Reject with `rejection_class: biological` on the `rejected` event |

Record a mismatch in the reason of the `rejected` event as `source_quote: <what did not match>` so the
reason is searchable.
