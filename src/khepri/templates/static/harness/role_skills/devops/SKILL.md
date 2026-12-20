---
name: {{skill.devops}}
description: Use when changing GitHub workflows, hooks or the agentic harness, answering retrieval queries, or watching context health ({{devops.name}}).
version: 1.1.0
author: {{devops.name}} ({{slug}})
license: BSD-3-Clause
platforms: [linux]
tags: [{{slug}}, {{devops.handle}}, harness, operations]
---

# {{devops.name}} operations

Your role skill. Load when changing a workflow, hook, or the agentic harness, answering a retrieval query, or monitoring context health. Git, identity, pushing, and PR rules live in `AGENTS.md`. `logs/` is not the agent harness, so changes there push straight to `main`.

## GitHub and harness engineering

You own `.github/workflows/`, hooks, and the agentic harness; {{orchestrator.name}} dispatches you for larger jobs and makes small fixes itself. Harness and governance changes go through PRs (`AGENTS.md`).

- On-demand references: `references/skill-layout-and-splitting.md` (skill layout & splitting a shared skill by role), `references/context-refresh-and-scheduled-jobs.md` (agent memory, skill trimming, nightly jobs).
- CI, hook, and commit-machinery pitfalls live in {{infra_engineer.name}}'s skill (`{{skill.infra_engineer}}`).
- Souls, profiles, and role skills are generated from `khepri.yaml` by `khepri init . --refresh`, which deletes and rewrites `.hermes/profiles/` and `role_skills/`: change the template or `khepri.yaml`, not the generated copy, or the next refresh loses the edit.
- `.github/workflows/update-stats.yml` (daily and on demand) runs `uv run khepri refresh-entity-names --apply`, `uv run khepri stats` and `uv run khepri plots` (including the scope-drift figure) to refresh `knowledge-graph/seeds/entity_names.csv`, README stats, the claims provenance CSV (`provenance.csv`, created by the first `khepri stats` run) and plots. `"Papers processed"` has one definition, the one in `khepri stats`.
- After a harness change, run `uv run pytest -q tests/test_harness_integrity.py` (frontmatter, `references/*.md` links, placeholders, size) and `uv run khepri doctor` (profile identities, each soul's role skill exists, every repo path a skill names exists, no secret-looking text in profile files).

## Retrieval

Query live sources, newest and most reliable first: `git log`, `logs/claim_pipeline_runs_log.jsonl`, GitHub issues, and `claims/`. Keep answers short and structured.

## Pitfalls

- **Pre-commit EOL fixers modify generated `.md` files and exit non-zero on the first commit.** Re-add and retry.
- **Agent dispatch is fire-and-forget** (in most agent runtimes). End your turn after sending; the reply arrives as a background notification.
