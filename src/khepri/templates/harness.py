"""Agentic harness templates: AGENTS.md, souls, role skills, skills README, runtime bridges.

The harness content lives as Markdown under ``templates/static/harness/`` with ``{{placeholder}}``
tokens (plain string replacement, no logic) so it can be backported from upstream swarms and
reviewed as prose rather than Python string literals:

    harness/AGENTS.md
    harness/skills_README.md
    harness/agents_personas.md                 -> .agents/rules/khepri-personas.md
    harness/souls/<role>.md                    -> .hermes/profiles/<handle>/SOUL.md
    harness/role_skills/<role>/SKILL.md        -> .hermes/agentic_harness/skills/role_skills/<handle>/<skill>/SKILL.md
    harness/role_skills/<role>/references/*.md -> .../role_skills/<handle>/<skill>/references/*.md
    harness/agent_skills/<role>/<base>/**.md   -> .hermes/agentic_harness/skills/agent_skills/<handle>/<slug>-<base>/**.md

Placeholders: ``{{slug}} {{github_repo}} {{bot_domain}} {{pi_name}} {{pi_email}} {{pi_github}}
{{coauthor_trailer}} {{disease}} {{disease_short}} {{mondo_id}}``, and for every role key R:
``{{R.name}} {{R.handle}} {{R.tag}} {{skill.R}}``.
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterator
from pathlib import Path

from khepri.config import KhepriConfig
from khepri.templates import STATIC_DIR

HARNESS_DIR = STATIC_DIR / "harness"

# Role key -> role-skill base name; the full skill name is "<slug>-<base>".
SKILL_BASES: dict[str, str] = {
    "orchestrator": "swarm-orchestration",
    "extractor": "extract-claims",
    "grounder": "ground-claims",
    "verifier": "verify-claims",
    "curator": "curate-claims",
    "statistician": "assess-evidence",
    "assertion_curator": "curate-assertions",
    "graph_builder": "graph-migrations",
    "infra_engineer": "git-commit-and-ci-editing",
    "devops": "swarm-operations",
}

# Optional secondary role skills owned by an existing role: role -> [(template_dir, base_name, placeholder_key)]
EXTRA_ROLE_SKILLS: dict[str, list[tuple[str, str, str]]] = {
    "grounder": [("grounder_questions", "curate-questions", "grounder_questions")],
}

SKILLS_REL = Path(".hermes") / "agentic_harness" / "skills"
_PLACEHOLDER_RE = re.compile(r"(?<!\$)\{\{\s*([A-Za-z_][A-Za-z0-9_.]*)\s*\}\}")


# Backend-specific harness text, selected by khepri.yaml project.graph_backend.
GRAPH_TEXT: dict[str, dict[str, str]] = {
    "neo4j": {
        "name": "Neo4j",
        "agents_section": """## Graph database: Neo4j

URI `bolt://localhost:7687`, user `neo4j` (both overridable in `khepri.yaml`). The password comes only from the `NEO4J_PASSWORD` environment variable (a GitHub secret of the same name in CI). Never hardcode it and never fall back to a default. If auth fails, stop and message {{orchestrator.name}}: repeated failures lock out every agent. Claim IDs (`uv run khepri ids accept|reject`) do not need the database.""",
        "builder_section": """## Running the builder (Neo4j)
The module docstring of `khepri.core.graph_builder` is the reference. `NEO4J_URI` and `NEO4J_PASSWORD` come from the environment, no default for either; do not guess the password after an auth failure. The build runs in one transaction. Flags:
- No flag: a dry run. It builds, checks and rolls back, then prints the report.
- `--apply`: commit, only when every check passes. `--schema` with `--apply` runs `knowledge-graph/schema/*.cypher` first.
- `--check`: exit 1 if a check fails or the running graph differs from a fresh build (drift between the claim files and the graph). Rolls back.
- `--schema-only`: run the schema files alone and print constraint and index counts before and after. Cannot be combined with the other flags.
- `NEO4J_URI` is explicit every time (the live graph is on port 7687). `--apply` and `--schema-only` on port 7687 also need `KHEPRI_BUILD_LIVE=1`; rehearse on a scratch instance first. A live `--apply` closes the paper issues whose claims are all accepted and built (`--no-close-issues` skips it).
- Order: dry run, read the report, then `--apply`. Before applying to the live graph, send the dry-run report to {{orchestrator.name}} (who asks {{pi_name}} first), then run `--check` after applying to confirm.""",
    },
    "ladybug": {
        "name": "LadybugDB",
        "agents_section": """## Graph database: LadybugDB

The graph is an embedded single-file LadybugDB database, `knowledge-graph/{{slug}}.lbug`, built by `uv run khepri build-graph` (install with `uv sync --extra ladybug`). There is no server and no password. The `.lbug` file is a build artifact (gitignored): rebuild it from the claim files, never edit it. Claim IDs (`uv run khepri ids accept|reject`) do not need the database.""",
        "builder_section": """## Running the builder (LadybugDB)
The module docstring of `khepri.core.ladybug_builder` is the reference. The build runs in a temporary directory next to the output and is swapped into place only when every check passes. Flags:
- No flag: a dry run. It builds and checks in a temporary directory, prints the report, and leaves `knowledge-graph/{{slug}}.lbug` untouched.
- `--apply`: swap the fresh build into place, only when every check passes.
- `--check`: exit 1 if a check fails or the existing `.lbug` differs from a fresh build (drift between the claim files and the graph). Writes nothing.
- `--fts`: also build the BM25 full-text index over claim text. `--output <path>` writes elsewhere (e.g. a scratch copy to rehearse on).
- Order: dry run, read the report, then `--apply`, then `--check` to confirm. Send the dry-run report to {{orchestrator.name}} before replacing the shared database file.""",
    },
}


_BOTH_INTRO = """## Graph databases: Neo4j and LadybugDB

This repository builds the same graph into both backends from the same claim files and seeds. `uv run khepri build-graph` builds LadybugDB; add `--backend neo4j` for Neo4j or `--backend all` for both. Each flag below applies to the backend that supports it."""


def graph_text(cfg: KhepriConfig) -> dict[str, str]:
    """Backend-specific harness blocks for the configured backend(s); ``both`` concatenates them."""
    backends = cfg.project.graph_backends
    if len(backends) == 1:
        return GRAPH_TEXT[backends[0]]
    parts = [GRAPH_TEXT[b] for b in backends]
    return {
        "name": " and ".join(t["name"] for t in parts),
        "agents_section": "\n\n".join(
            [_BOTH_INTRO] + [t["agents_section"].replace("## Graph database: ", "### ") for t in parts]
        ),
        "builder_section": "\n\n".join(t["builder_section"] for t in parts),
    }


def skill_name(cfg: KhepriConfig, role: str) -> str:
    return f"{cfg.project.slug}-{SKILL_BASES[role]}"


def placeholders(cfg: KhepriConfig) -> dict[str, str]:
    p, d = cfg.project, cfg.disease
    values = {
        "slug": p.slug,
        "github_repo": p.github_repo,
        "bot_domain": p.bot_domain,
        "pi_name": p.pi_name,
        "pi_email": p.pi_email,
        "pi_github": p.pi_github,
        "coauthor_trailer": cfg.coauthor_trailer,
        "disease": d.name,
        "disease_short": d.short_name,
        "mondo_id": d.mondo_id or "MONDO:<id>",
    }
    for key, text in graph_text(cfg).items():
        values[f"graph.{key}"] = text
    for agent in cfg.ordered_agents():
        values[f"{agent.role}.name"] = agent.name
        values[f"{agent.role}.handle"] = agent.handle
        values[f"{agent.role}.tag"] = agent.tag
        values[f"skill.{agent.role}"] = skill_name(cfg, agent.role)
        for _tpl_dir, base, pkey in EXTRA_ROLE_SKILLS.get(agent.role, ()):
            values[f"skill.{pkey}"] = f"{cfg.project.slug}-{base}"
    return values


def render(text: str, cfg: KhepriConfig, *, source: str = "<template>") -> str:
    """Substitute every ``{{key}}``; unknown keys are an error so typos never ship."""
    values = placeholders(cfg)

    def sub(m: re.Match[str]) -> str:
        key = m.group(1)
        if key not in values:
            raise KeyError(f"{source}: unknown harness placeholder {{{{{key}}}}}")
        return values[key]

    out = _PLACEHOLDER_RE.sub(sub, text)
    return _PLACEHOLDER_RE.sub(sub, out)  # graph.* sections may themselves contain placeholders


def _read(rel: str | Path) -> tuple[str, str]:
    path = HARNESS_DIR / rel
    return path.read_text(encoding="utf-8"), str(path.relative_to(HARNESS_DIR))


def render_agents_md(cfg: KhepriConfig) -> str:
    return render(_read("AGENTS.md")[0], cfg, source="AGENTS.md")


def render_skills_readme(cfg: KhepriConfig) -> str:
    return render(_read("skills_README.md")[0], cfg, source="skills_README.md")


def render_personas_rule(cfg: KhepriConfig) -> str:
    return render(_read("agents_personas.md")[0], cfg, source="agents_personas.md")


def render_soul(role: str, cfg: KhepriConfig) -> str:
    text, src = _read(Path("souls") / f"{role}.md")
    return render(text, cfg, source=src)


def iter_role_skill_files(role: str, cfg: KhepriConfig) -> Iterator[tuple[Path, str]]:
    """Yield (repo-relative destination, rendered text) for one role's skill directory (and any secondary role skills)."""
    agent = cfg.agent(role)
    groups: list[tuple[Path, Path]] = [
        (HARNESS_DIR / "role_skills" / role, SKILLS_REL / "role_skills" / agent.handle / skill_name(cfg, role))
    ]
    for tpl_dir, base, _pkey in EXTRA_ROLE_SKILLS.get(role, ()):
        groups.append((HARNESS_DIR / "role_skills" / tpl_dir, SKILLS_REL / "role_skills" / agent.handle / f"{cfg.project.slug}-{base}"))
    for src_dir, dest_dir in groups:
        if not src_dir.is_dir():
            continue
        for src in sorted(p for p in src_dir.rglob("*.md") if p.is_file()):
            rel = src.relative_to(src_dir)
            yield dest_dir / rel, render(src.read_text(encoding="utf-8"), cfg, source=str(src.relative_to(HARNESS_DIR)))


def iter_agent_skill_files(role: str, cfg: KhepriConfig) -> Iterator[tuple[Path, str]]:
    """Yield (destination, rendered text) for the generated agent skills of one role, if any.

    Upstream keeps a few per-agent skills (e.g. the orchestrator's harness-changes skill) next to
    the agent skills agents write themselves; only the directories khepri ships are generated.
    """
    root = HARNESS_DIR / "agent_skills" / role
    if not root.is_dir():
        return
    agent = cfg.agent(role)
    for skill_dir in sorted(d for d in root.iterdir() if d.is_dir()):
        dest_dir = SKILLS_REL / "agent_skills" / agent.handle / f"{cfg.project.slug}-{skill_dir.name}"
        for src in sorted(p for p in skill_dir.rglob("*.md") if p.is_file()):
            yield dest_dir / src.relative_to(skill_dir), render(
                src.read_text(encoding="utf-8"), cfg, source=str(src.relative_to(HARNESS_DIR)))


def render_skills_json(cfg: KhepriConfig) -> str:
    """Skill registry for runtimes that read `.agents/skills.json` (role + agent skill dirs)."""
    entries = [{"path": str(SKILLS_REL / "role_skills" / a.handle)} for a in cfg.ordered_agents()]
    entries += [{"path": str(SKILLS_REL / "agent_skills" / a.handle)} for a in cfg.ordered_agents()]
    return json.dumps({"entries": entries}, indent=2) + "\n"
