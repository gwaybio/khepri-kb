# Paper tracking vs the knowledge graph

## Architectural decision (settled)

**The graph = claims only.** The graph holds Claims, entities, typed edges and Publication nodes reached through `EXTRACTED_FROM`. Paper *tracking* (queued / in progress / done / skipped) is pipeline provenance, not scientific knowledge, and stays out of Neo4j.

Paper tracking lives in files and GitHub:
- `literature/processed.md` (written by `uv run khepri queue record-processed` / `push-worktree --record-*`), paper issues and their labels (`ready`), and `logs/claim_pipeline_runs_log.jsonl`.
- The PMID→claim relationship already lives in each claim JSON's `source_pmid`: `grep -l '"source_pmid": "<PMID>"' claims/accepted/*.json`.

## Agent query interface

Agents call a small command and consume a small answer; never load whole logs into context:

```bash
uv run khepri queue dedup-check --pmids <PMID> [<PMID> ...]   # before opening any paper issue
uv run khepri queue list-ready --limit 20                        # papers ready for extraction
```

## Cited primary papers from reviews

Review claims are leads (`source_tier: secondary`, `cited_pmids`); their cited primary papers are queued as paper issues with `uv run khepri queue queue-cited --pmids ... --source-issue <N>` (dry run first, show {{pi_name}} the selection). There is no separate reading-queue file.

## Status dashboard

For displaying swarm state to {{pi_name}}, an HTML page written to the scratch directory (and shown in your runtime's preview pane, if it has one) persists better than prose updates. Include: accepted/pending/rejected claim counts as large numbers, recent completions, open PRs with scientific-governance vs fast-path labels, blockers, and next actions.
