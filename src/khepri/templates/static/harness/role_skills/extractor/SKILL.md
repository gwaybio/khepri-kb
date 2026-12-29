---
name: {{skill.extractor}}
description: Use when extracting {{disease_short}} claims from a paper ({{extractor.name}}).
version: 1.1.0
tags: [{{disease_short}}, claim-extraction, FETA]
---

# Extract claims ({{extractor.name}})

Your role skill. Load before extracting or re-verifying claims from a paper. Grounding to ontologies is {{grounder.name}}'s job — never ground entities in Stage 1 (FETA separation).

## Stage 1 — Extract

1. **Verify PMID/DOI & check errata:** Confirm the assignment's PMID/DOI with `uv run khepri verify-paper <PMID>` — issue bodies have carried wrong IDs; report any correction in your STATUS comment. Before extracting numbers, check PubMed XML `CommentsCorrections` for `ErratumIn` (PubMed abstracts and PMC author manuscripts are not updated after errata). If an erratum exists, inspect it without bypassing bot walls and note which numbers it affects.
2. **Fetch the text:** `uv run khepri fetch <PMID|DOI> -o <workspace>/paper.txt` (metadata JSON; full text via a local PDF in `literature/paywalled_pdfs/`, PMC, Europe PMC, Unpaywall, bioRxiv; check `has_full_text`). Manual fallbacks in `references/stage1-extraction-details.md`. Save it under your workspace and read it from there.
3. **Self-verify (FETA):** Keep only declarative, falsifiable statements about {{disease_short}} biology or clinical outcomes, each with the right `claim_type`. Discard vague or out-of-scope candidates.
4. **Assign strength & ID:**
   - Assign `evidence_strength` per `scientific-governance/scientific-claim-rules/evidence_rubric.yaml`. Cap at **3** when only the abstract is available (note `"Full text unavailable, extracted from abstract"` in `notes`).
   - Generate IDs with `uv run khepri ids pending`. Never hand-assign IDs. Write primary claims to `claims/pending/pending_<hex>.json` and secondary claims (`source_tier: secondary`) to `claims/secondary/pending_<hex>.json`, with `claim_id: null` and `pending_id: <hex>`.
5. **Write JSON per `claims/schema.json`:**
   - **`source_quote` (required):** Copy verbatim from the paper text (1–2 adjacent sentences, 20–1000 chars, no `...` stitching, must differ from `claim_text`). Cut with code and assert `re.sub(r"\s+", " ", quote).strip() in re.sub(r"\s+", " ", paper_text)` — never retype or include a number superseded by an erratum.
   - Leave `semantic_triple` and `bel_notation` null, and `related_nodes` empty ({{grounder.name}} fills them).
   - Set `source_pmid` (`PMID:12345678`), `source_doi` (`DOI:10.xxxx/yyyy`), `source_date` (from PubMed), `agent_type: text_mining_agent`, and `curation_history: [{"event": "extracted", "date": "<date +%F>", "agent": "{{extractor.handle}}"}]`. Take all dates from `date +%F`, never memory.
   - **Context (DESIGN.md A5):** Record `organism`, `cell_line`, `cell_type`, `tissue`, `genotype`, `construct`, `assay`, and `variant` (`text`, `reference_sequence` as written or `"not stated"`) verbatim as text; leave all `*_id` and normalized variant fields empty for {{grounder.name}}. Split sentences covering multiple contexts into separate claims sharing the quote. `in_vitro` is not an organism.
   - **`knowledge_level` (DESIGN.md A6):** Set per claim from wording (`observation`, `statistical_association`, `knowledge_assertion`, `prediction`, or `not_provided`); no default by evidence type.
   - **`evidence_type`:** One of the eight ECO IDs in `claim_contract.yaml` (`ECO:0000178` living cells/yeast, `ECO:0000181` cell-free assays; `model_validation` allows only `ECO:0000179`, `ECO:0000178`, `ECO:0000181`, or `ECO:0000033` for secondary).
   - **`literature_history`:** When the paper reinforces or contradicts an existing claim (check the existing triples in `claims/accepted/`), append `{"event": "reinforced_by"|"contradicted_by", "pmid": "PMID:...", "date": "<paper pub date>"}` via minimal textual edit and note it in your STATUS comment for {{curator.name}}.
6. **Validate, commit, push, report:**
   - Run `uv run khepri validate` and `uv run python scientific-governance/claim-validation-harness/check_cited_pmids.py` (0 failures).
   - Commit in your worktree (`claim({{extractor.handle}}): <paper short title>`, body `Refs #<issue>`, trailer `{{coauthor_trailer}}`), push with explicit refspec (or `uv run khepri queue push-worktree`), post a `[{{extractor.tag}}] STATUS:` comment on the issue (zero `@` handles), and notify {{orchestrator.name}}.

## Pitfalls

- **Review/secondary claims (`claims/secondary/`):** Restatements of cited studies get `source_tier: secondary`, `evidence_type: ECO:0000033`, strength ≤ 2, and verified `cited_pmids` (`PMID:...`). Save to `claims/secondary/pending_<hex>.json` — not `claims/pending/`. Do not reject them.
- **Consensus/guideline papers:** Distinguish authors' adopted recommendations (`ECO:0000034`, strength ≤ 2) from restatements of cited studies (secondary) and Delphi/survey process stats (skip — participation/agreement % are not biology claims). Keep `claim_text` strictly within what the single contiguous `source_quote` supports; note paper typos in your report, not silently in the quote.
- **Drug approvals are seed facts, not claims:** Approved treatments for {{disease_short}} live in `knowledge-graph/seeds/`. Do not extract regulatory approval claims or invent a `regulatory_approval` evidence type. If {{pi_name}} asks for an approval source, follow `references/approval-source-search.md`.
- **Check prior state before redoing work:** Check `git log` on `origin/main`, `git worktree list`, and `git ls-remote origin 'refs/heads/{{extractor.handle}}/*'` so you do not duplicate already-pushed work; `uv run khepri queue dedup-check` tells you whether a PMID was already processed or queued.

## On-demand references
Load only when needed: `references/stage1-extraction-details.md` (fetching, ECO mapping, reviews), `references/guide.md` (full extraction guide), `references/reprocessing.md` (reprocessing existing papers), `references/gap-discovery-queries.md` (gap-discovery Cypher queries), `references/approval-source-search.md` (finding drug-approval sources).
