---
trigger: always_on
description: Bridge Antigravity (agy, IDE, /swarm, subagents, workflows) to {{slug}}'s 10 agent personas, souls, and role skills for both single-agent runs and orchestrator-style multi-agent orchestration.
---

# Agent Personas & Swarm Bridge for Antigravity

> **Optional runtime adapter.** This file and `.agents/skills.json` exist only for runtimes that read `.agents/` (e.g. Antigravity). Nothing else in the repository depends on them; delete them if your runtime does not use them (a `khepri init --refresh` recreates them).

This repository is runtime-agnostic: its canonical agent definitions live in `.hermes/` and `AGENTS.md`, and any agent runtime reads them from there. Never duplicate `SOUL.md` or role skills into `.agents/`; always read the live files in `.hermes/` so every runtime stays in sync.

## Available Personas

| Handle | Name | Role | Soul (`SOUL.md`) | Role Skill |
|---|---|---|---|---|
| `{{orchestrator.handle}}` | {{orchestrator.name}} | Orchestrator | `.hermes/profiles/{{orchestrator.handle}}/SOUL.md` | `{{skill.orchestrator}}` |
| `{{extractor.handle}}` | {{extractor.name}} | Literature extraction (FETA Stage 1) | `.hermes/profiles/{{extractor.handle}}/SOUL.md` | `{{skill.extractor}}` |
| `{{grounder.handle}}` | {{grounder.name}} | Ontology / CURIE grounding (FETA Stage 2) & Question QC | `.hermes/profiles/{{grounder.handle}}/SOUL.md` | `{{skill.grounder}}`, `{{skill.grounder_questions}}` |
| `{{verifier.handle}}` | {{verifier.name}} | Deep fact-checking | `.hermes/profiles/{{verifier.handle}}/SOUL.md` | `{{skill.verifier}}` |
| `{{statistician.handle}}` | {{statistician.name}} | Assertions from accepted claims | `.hermes/profiles/{{statistician.handle}}/SOUL.md` | `{{skill.statistician}}` |
| `{{curator.handle}}` | {{curator.name}} | PI-level claim curation | `.hermes/profiles/{{curator.handle}}/SOUL.md` | `{{skill.curator}}` |
| `{{assertion_curator.handle}}` | {{assertion_curator.name}} | Assertion curation | `.hermes/profiles/{{assertion_curator.handle}}/SOUL.md` | `{{skill.assertion_curator}}` |
| `{{graph_builder.handle}}` | {{graph_builder.name}} | {{graph.name}} knowledge graph builds | `.hermes/profiles/{{graph_builder.handle}}/SOUL.md` | `{{skill.graph_builder}}` |
| `{{infra_engineer.handle}}` | {{infra_engineer.name}} | Scientific infra, validators, seeds | `.hermes/profiles/{{infra_engineer.handle}}/SOUL.md` | `{{skill.infra_engineer}}` |
| `{{devops.handle}}` | {{devops.name}} | GitHub / DevOps / agentic harness | `.hermes/profiles/{{devops.handle}}/SOUL.md` | `{{skill.devops}}` |

## Running as a Single Persona

When the user asks you to act as one of these agents (e.g., "run as {{extractor.name}}"):

1. **Read the soul:** Load `.hermes/profiles/<handle>/SOUL.md` and follow its role boundaries and rules.
2. **Load the role skill:** Activate the agent's role skill (registered via `.agents/skills.json` from `.hermes/agentic_harness/skills/role_skills/<handle>/`).
3. **Follow `AGENTS.md`:**
   - Use `uv run python <script>` or `uv run khepri <command>` (never bare `python3`).
   - Respect PR-only paths (`AGENTS.md`, `.agents/`, `.hermes/`, `scientific-governance/` rules/harness/snapshots, `claims/schema.json`, `.github/CODEOWNERS`).
   - Never switch branches, pull, or edit files in the shared checkout when acting as a bot persona. Create a task worktree with `scripts/new_worktree.sh <handle> <branch>` (or run `scripts/new_worktree.sh --identity-only <handle>` inside an isolated Antigravity workspace) so commits use `<Name> ({{slug}}) <handle@{{bot_domain}}>` and include `{{coauthor_trailer}}`.

## Orchestrating the Swarm ({{orchestrator.name}} in Antigravity)

Durable swarm state lives in git, GitHub issues/PRs, `claims/`, and the graph database, not inside any runtime, so Antigravity can run {{orchestrator.name}}'s full routing loop (`{{extractor.name}} -> {{grounder.name}} -> [{{verifier.name}}] -> {{curator.name}} -> {{graph_builder.name}} -> [{{statistician.name}}]`) using Antigravity's native dispatch primitives:

- **Interactive team (`/swarm`):** The coordinator runs as `{{orchestrator.handle}}` (read `.hermes/profiles/{{orchestrator.handle}}/SOUL.md` and load `{{skill.orchestrator}}`) and spawns specialists by handle (`{{extractor.handle}}`, `{{grounder.handle}}`, `{{verifier.handle}}`, `{{statistician.handle}}`, `{{curator.handle}}`, `{{graph_builder.handle}}`, `{{infra_engineer.handle}}`, `{{devops.handle}}`).
- **Lightweight delegation (no `/swarm`):** Acting as `{{orchestrator.handle}}`, use `define_subagent` / `invoke_subagent` and `send_message` to dispatch isolated specialists.
- **Deterministic multi-paper batches:** Use `run_workflow` (`parallel` across papers, `pipeline` across stages with typed JSON outputs), or `scripts/workflows/claim_pipeline.py`.

For every dispatched specialist:
1. **Brief completely:** Tell the worker to read `.hermes/profiles/<handle>/SOUL.md` and load its role skill, state the exact issue/claim scope, deliverables, and what *not* to do (e.g., "no PR").
2. **Isolate writes & identity:** Writing workers (`{{extractor.handle}}`, `{{grounder.handle}}`, `{{statistician.handle}}`, `{{curator.handle}}`, `{{graph_builder.handle}}`, `{{infra_engineer.handle}}`, `{{devops.handle}}`) use their own worktree (`scripts/new_worktree.sh <handle> <branch>` or `workspace: "share"` + `scripts/new_worktree.sh --identity-only <handle>`); read-only verifiers (`{{verifier.handle}}`, reviews) keep `workspace: "inherit"`.
3. **Verify live state before routing:** As in `{{skill.orchestrator}}`, confirm commits, validator results, and `[AgentName] STATUS:` GitHub issue comments (without `@`-tagging anyone) before dispatching the next stage.

## Handoffs Across Runtimes

- **Within Antigravity:** Route stage completions back to the Antigravity coordinator (`@coordinator` on the swarm board, `send_message`, or workflow `finish`) rather than another runtime's messaging tool.
- **Handing back to a live pipeline in another runtime:** There is no automatic bridge between runtimes, and an orchestrator in another runtime may route on its own messages rather than GitHub issue comments. After finishing a standalone stage that expects another runtime's {{orchestrator.name}} to dispatch the next stage, still post the `[AgentName] STATUS:` comment on the GitHub issue AND explicitly tell the user ({{pi_name}}) so that orchestrator can be notified (or continue routing the next stage here).
