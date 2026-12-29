# Paper tracking vs the knowledge graph

## Architectural decision (settled)

**The graph = claims only.** The graph holds Claims, entities, typed edges and Publication nodes reached through `EXTRACTED_FROM`. Paper *tracking* (queued / in progress / done / skipped) is pipeline provenance, not scientific knowledge, and stays out of {{graph.name}}.

Rationale: mixing paper tracking into the graph conflates two distinct concerns. File- and issue-based tracking is always available (no daemon dependency), zero-latency, grep-able from the shell, and simple to maintain.

Paper tracking lives in files and GitHub:
- `literature/processed.md` (written by `uv run khepri queue record-processed` / `push-worktree --record-*`), paper issues and their labels (`ready`), and `logs/claim_pipeline_runs_log.jsonl`.
- The PMID→claim relationship already lives in each claim JSON's `source_pmid`: `grep -l '"source_pmid": "<PMID>"' claims/accepted/*.json`. The provenance CSV that `khepri stats` writes next to the claim folders (`provenance.csv`) is the accepted-only view.

There is no claims table outside the claim files: claim deduplication happens in the graph through CURIE identity on entity nodes.

## Agent query interface

Agents call a small command and consume a small answer (tens of bytes, not kilobytes); never load whole logs or the tracking files into context:

```bash
uv run khepri queue dedup-check --pmids <PMID> [<PMID> ...]   # run before opening any paper issue
uv run khepri queue list-ready --limit 20                        # papers ready for extraction
uv run khepri verify-paper <PMID> (or --doi <DOI>)              # check a paper exists before queueing it
```

## Sync strategy

{{extractor.name}} records a paper when the extraction commit lands (`khepri queue record-processed` or `push-worktree --record-*`), so the tracking state changes in the same commit as the claims.

## Cited primary papers from reviews

Review claims are leads (`source_tier: secondary`, `cited_pmids`): the review-sourced leads in `claims/secondary/` are fact-checked against the primary papers the review cites. Those primary papers are queued as paper issues with `uv run khepri queue queue-cited --pmids ... --source-issue <N>` (dry run first, show {{pi_name}} the selection). There is no separate reading-queue file, and no scheduled job maintains one. {{extractor.name}} runs the dedup check before opening any paper issue.

## Status dashboard

For displaying swarm state to {{pi_name}}, an HTML page written to the scratch directory (and shown in your runtime's preview pane, if it has one) persists across the conversation and does not get lost like prose updates do. Include: accepted/pending/rejected claim counts as large numbers, recent completions, open PRs with scientific-governance vs fast-path labels, blockers, and next actions.
