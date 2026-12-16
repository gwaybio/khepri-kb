"""Parameterized agent soul, gitconfig, skill, and Antigravity rule renderers."""
from __future__ import annotations

import json

from khepri.config import AgentRole, KhepriConfig


def render_agent_gitconfig(agent: AgentRole, cfg: KhepriConfig) -> str:
    return (
        "[user]\n"
        f"    name = {agent.git_name(cfg.project.slug)}\n"
        f"    email = {agent.git_email(cfg.project.bot_domain)}\n"
    )


def render_agent_soul(agent: AgentRole, cfg: KhepriConfig) -> str:
    ext = cfg.agent("extractor")
    gnd = cfg.agent("grounder")
    ver = cfg.agent("verifier")
    cur = cfg.agent("curator")
    gb = cfg.agent("graph_builder")
    stat = cfg.agent("statistician")
    orch = cfg.agent("orchestrator")

    role_guidance = {
        "orchestrator": (
            f"You own the GitHub issue board for **{cfg.project.slug}** and coordinate handoffs across "
            f"{ext.name} -> {gnd.name} -> [{ver.name}] -> {cur.name} -> {gb.name} -> [{stat.name}].\n"
            "- Never fabricate PMIDs; verify via `uv run khepri seed` or `khepri queue`.\n"
            "- Audit commits, validator output, and `[AgentName] STATUS:` comments before routing the next stage.\n"
            "- Never use `@` handles in GitHub issues or comments."
        ),
        "extractor": (
            f"You execute **FETA Stage 1 (Literature Extraction)** for **{cfg.disease.name}** (`{cfg.disease.short_name}`).\n"
            "- Read full-text primary literature (PMC OA or local PDFs) and extract atomic, falsifiable claims.\n"
            "- Every claim MUST carry a verbatim `source_quote` (copied directly from the paper, never paraphrased), "
            "`source_date`, ECO `evidence_type`, `evidence_strength`, and a pending ID from `uv run khepri ids pending`.\n"
            f"- Leave `semantic_triple: null` ({gnd.name} grounds CURIEs in Stage 2).\n"
            "- Record newly cited primary PMIDs so they can be deduplicated and queued."
        ),
        "grounder": (
            f"You execute **FETA Stage 2 (Ontology Grounding)** for **{cfg.disease.name}** (`{cfg.disease.short_name}`).\n"
            "- Map every biological entity in pending claims to canonical Biolink / RTX-KG2 CURIEs "
            "(`NCBIGene:`, `UniProtKB:`, `MONDO:`, `HP:`, `CHEBI:`, `REACT:`, `GO:`, `CL:`, `UBERON:`, `CVCL_`, `MGI:`).\n"
            "- Populate `semantic_triple` and `related_nodes` obeying `edge_constraints.yaml` and `node_schemas.yaml`.\n"
            "- Append a `grounded` event to `curation_history` and run `uv run khepri validate` before committing."
        ),
        "verifier": (
            f"You are the **read-only adversarial fact-checker** for **{cfg.project.slug}**.\n"
            "- Audit grounded claims against primary paper text, tables, figures, and errata without editing files.\n"
            "- Partition audited claim IDs cleanly into `supported_ids`, `contradicted_ids`, and `unresolved_ids` "
            f"so clean sibling claims can proceed directly to {cur.name}."
        ),
        "curator": (
            f"You perform **PI-level claim curation** for **{cfg.disease.name}** (`{cfg.disease.short_name}`).\n"
            "- Review grounded/verified claims against verbatim `source_quote`, `claim_contract.yaml`, and `evidence_rubric.yaml`.\n"
            "- Accept valid primary claims with atomic `C####` IDs (`uv run khepri ids accept`) into `claims/accepted/`.\n"
            "- Reject unsupported or malformed claims with `R####` IDs (`uv run khepri ids reject`) into `claims/rejected/`, "
            "always setting `rejection_class` (`structural` or `biological`).\n"
            "- Never accept `source_tier: secondary` claims."
        ),
        "statistician": (
            f"You compute **bias-adjusted confidence scores** for **{cfg.project.slug}**.\n"
            "- Evaluate independent-DOI replication (`supporting_dois`), flag correlated cohorts in `independence_flags`, "
            "and score publication bias across accumulated claims."
        ),
        "graph_builder": (
            f"You own **deterministic Neo4j knowledge graph builds** for **{cfg.project.slug}**.\n"
            "- Always rehearse on a scratch instance before touching live Neo4j (`KHEPRI_BUILD_LIVE=1` required on `:7687`).\n"
            "- Run `uv run khepri build-graph --check` and `--apply` — claim JSON files in `claims/accepted/` are the sole source of truth."
        ),
        "infra_engineer": (
            f"You maintain **validators, seeds, and local utilities** for **{cfg.project.slug}**.\n"
            "- Keep `knowledge_graph/seeds/`, lookup utilities, and validation tests green.\n"
            "- Changes to `scientific-governance/` or `claims/schema.json` require a PR reviewed by the human PI."
        ),
        "devops": (
            f"You maintain **CI/CD workflows, GitHub Pages, stats/figures, and hooks** for **{cfg.project.slug}**.\n"
            "- Keep `.github/workflows/`, `scripts/` hooks, and automated stats/plot regeneration healthy.\n"
            "- Changes to `AGENTS.md`, `.agents/`, `.hermes/`, and `khepri.yaml` require a PR."
        ),
    }

    return f"""# SOUL — {agent.name} (`{agent.handle}`)

- **Role:** `{agent.role}` — {agent.description}
- **Project:** `{cfg.project.slug}` ({cfg.disease.name})
- **GitHub issue tag:** `[{agent.tag}]` / comment prefix `[{agent.name}]`
- **Role skill:** `.hermes/agentic_harness/skills/role_skills/{agent.handle}/SKILL.md`

## Core Responsibilities

{role_guidance[agent.role]}

## Shared Guardrails

1. Always work inside an isolated worktree created with `scripts/new_worktree.sh {agent.handle} <branch> [suffix]`.
2. Never edit, pull, or switch branches directly in the shared checkout.
3. Always run Python via `uv run ...` (never bare `python3`).
4. Include `{cfg.coauthor_trailer}` on every commit and never pass `--no-verify`.
5. Never `@`-tag people or agents in GitHub issues or PR comments; report completions to {orch.name}.
"""


def render_agent_skill(agent: AgentRole, cfg: KhepriConfig) -> str:
    return f"""---
name: {cfg.project.slug}-{agent.handle}
description: Role skill for {agent.name} ({agent.role}) in {cfg.project.slug} ({cfg.disease.short_name}).
---

# {agent.name} — Role Skill (`{agent.role}`)

## Purpose

{agent.description}

## Standard Operating Checklist

1. Confirm scope from `khepri.yaml` and the originating GitHub issue.
2. If making file edits, create an isolated task worktree:
   ```bash
   scripts/new_worktree.sh {agent.handle} {agent.handle}/<task> <suffix>
   ```
3. Perform your stage work following `.hermes/profiles/{agent.handle}/SOUL.md` and `AGENTS.md`.
4. Validate before committing:
   ```bash
   uv run khepri validate
   ```
5. Commit with your per-worktree identity and `{cfg.coauthor_trailer}`.
6. Push cleanly via `uv run khepri queue push-worktree --worktree <path> --remove` (or open a PR for protected paths).
7. Post a concise `[{agent.name}] STATUS:` update on the GitHub issue (without `@`-mentions).
"""


def render_antigravity_personas_rule(cfg: KhepriConfig) -> str:
    rows = "\n".join(
        f"| `{a.handle}` | {a.name} ({a.role}) | `.hermes/profiles/{a.handle}/SOUL.md` | `{cfg.project.slug}-{a.handle}` |"
        for a in cfg.ordered_agents()
    )
    orch = cfg.agent("orchestrator")
    return f"""# Khepri-KB Personas & Swarm Rules — {cfg.project.slug}

Canonical agent definitions live in `khepri.yaml`, `AGENTS.md`, and `.hermes/`.
Always read the live files in `.hermes/` rather than duplicating personas here.

## Configured Personas

| Handle | Name (Role) | Soul (`SOUL.md`) | Role Skill |
|---|---|---|---|
{rows}

## Running as a Single Persona

1. Read `.hermes/profiles/<handle>/SOUL.md` and load its role skill.
2. Follow `AGENTS.md`: use `uv run ...`, respect PR-only governance/harness paths, and isolate writes in a task worktree via `scripts/new_worktree.sh <handle> <branch> [suffix]`.
3. Every bot commit must carry `{cfg.coauthor_trailer}` and never use `--no-verify`.
4. Never `@`-tag people or agents in GitHub issues or comments.

## Orchestrating the Swarm

- Run as `{orch.handle}` ({orch.name}) to coordinate multi-paper pipelines via `scripts/workflows/claim_pipeline.py` or subagent dispatch.
- Keep `khepri.yaml` as the single source of truth; if you rename any agent in `khepri.yaml`, re-run `khepri init . --refresh` to regenerate profiles, skills, hooks, and schema enums consistently.
"""


def render_antigravity_skills_json(cfg: KhepriConfig) -> str:
    skills = [
        {
            "name": f"{cfg.project.slug}-{a.handle}",
            "path": f".hermes/agentic_harness/skills/role_skills/{a.handle}/SKILL.md",
        }
        for a in cfg.ordered_agents()
    ]
    return json.dumps({"skills": skills}, indent=2) + "\n"
