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
    "statistician": "score-confidence",
    "graph_builder": "graph-migrations",
    "infra_engineer": "git-commit-and-ci-editing",
    "devops": "swarm-operations",
}

SKILLS_REL = Path(".hermes") / "agentic_harness" / "skills"
_PLACEHOLDER_RE = re.compile(r"(?<!\$)\{\{\s*([A-Za-z_][A-Za-z0-9_.]*)\s*\}\}")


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
    for agent in cfg.ordered_agents():
        values[f"{agent.role}.name"] = agent.name
        values[f"{agent.role}.handle"] = agent.handle
        values[f"{agent.role}.tag"] = agent.tag
        values[f"skill.{agent.role}"] = skill_name(cfg, agent.role)
    return values


def render(text: str, cfg: KhepriConfig, *, source: str = "<template>") -> str:
    """Substitute every ``{{key}}``; unknown keys are an error so typos never ship."""
    values = placeholders(cfg)

    def sub(m: re.Match[str]) -> str:
        key = m.group(1)
        if key not in values:
            raise KeyError(f"{source}: unknown harness placeholder {{{{{key}}}}}")
        return values[key]

    return _PLACEHOLDER_RE.sub(sub, text)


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
    """Yield (repo-relative destination, rendered text) for one role's skill directory."""
    src_dir = HARNESS_DIR / "role_skills" / role
    agent = cfg.agent(role)
    dest_dir = SKILLS_REL / "role_skills" / agent.handle / skill_name(cfg, role)
    for src in sorted(p for p in src_dir.rglob("*.md") if p.is_file()):
        rel = src.relative_to(src_dir)
        yield dest_dir / rel, render(src.read_text(encoding="utf-8"), cfg, source=str(src.relative_to(HARNESS_DIR)))


def render_skills_json(cfg: KhepriConfig) -> str:
    """Skill registry for runtimes that read `.agents/skills.json` (role + agent skill dirs)."""
    entries = [{"path": str(SKILLS_REL / "role_skills" / a.handle)} for a in cfg.ordered_agents()]
    entries += [{"path": str(SKILLS_REL / "agent_skills" / a.handle)} for a in cfg.ordered_agents()]
    return json.dumps({"entries": entries}, indent=2) + "\n"
