"""Runtime-agnostic consistency checks for the agentic harness in a disease repository.

Checks what any agent runtime relies on, from the tracked files alone:

- every agent in ``khepri.yaml`` has ``.hermes/profiles/<handle>/{SOUL.md,gitconfig}``;
- each gitconfig carries that agent's identity (``<Name> (<slug>) <handle>@<bot_domain>``);
- each SOUL.md names its role skill (``role skill is `<name>` ``) and that skill exists under
  ``role_skills/<handle>/<name>/SKILL.md``;
- every repo path or ``references/`` file a skill names in backticks exists (rename/deletion drift);
- no tracked profile file contains something that looks like a secret.

Checks of a specific agent runtime's live configuration are out of scope.
"""
from __future__ import annotations

import re
from pathlib import Path

from khepri.config import KhepriConfig

SKILLS_REL = Path(".hermes") / "agentic_harness" / "skills"
SECRET = re.compile(
    r"(api[_-]?key|token|secret|password|bearer)\s*[:=]\s*['\"]?[A-Za-z0-9_\-]{12,}"
    r"|sk-[A-Za-z0-9]{10,}|ghp_[A-Za-z0-9]{10,}|xox[bp]-",
    re.I,
)
SKILL_PATH = re.compile(
    r"`((?:scripts|literature|knowledge-graph|scientific-governance|claims|docs|tests|logs|site|\.github|\.hermes|\.agents|references)/[^`\s]*)"
)
# Paths agents create on demand or keep untracked; a skill may name them before they exist.
MAY_NOT_EXIST = ("literature/paywalled_pdfs", "knowledge-graph/queries", "docs/", "logs/", "questions/backlog.jsonl")
ROLE_SKILL_RE = re.compile(r"role skill is `([^`]+)`")


def profile_problems(root: Path, cfg: KhepriConfig) -> list[str]:
    out: list[str] = []
    for a in cfg.ordered_agents():
        pdir = root / ".hermes" / "profiles" / a.handle
        for name in ("SOUL.md", "gitconfig"):
            if not (pdir / name).is_file():
                out.append(f"{a.handle}: .hermes/profiles/{a.handle}/{name} is missing")
        git = pdir / "gitconfig"
        if git.is_file():
            g = git.read_text(encoding="utf-8")
            want_name, want_email = a.git_name(cfg.project.slug), a.git_email(cfg.project.bot_domain)
            if f"name = {want_name}" not in g or f"email = {want_email}" not in g:
                out.append(f"{a.handle}: gitconfig identity is not '{want_name} <{want_email}>'")
        soul = pdir / "SOUL.md"
        if soul.is_file():
            named = ROLE_SKILL_RE.findall(soul.read_text(encoding="utf-8"))
            if not named:
                out.append(f"{a.handle}: SOUL.md does not name the agent's role skill")
            for skill in named:
                if not (root / SKILLS_REL / "role_skills" / a.handle / skill / "SKILL.md").is_file():
                    out.append(f"{a.handle}: SOUL.md names role skill {skill}, which does not exist under role_skills/{a.handle}/")
        for f in sorted(p for p in pdir.rglob("*") if p.is_file()) if pdir.is_dir() else []:
            try:
                text = f.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            if SECRET.search(text):
                out.append(f"{a.handle}: {f.relative_to(root)} contains something that looks like a secret")
    return out


def skill_path_problems(root: Path) -> list[str]:
    """Every repo path or references/ file a skill names in backticks must exist."""
    out: list[str] = []
    skills_root = root / SKILLS_REL
    for md in sorted(skills_root.rglob("*.md")):
        skill_dir = next((p for p in md.parents if (p / "SKILL.md").is_file() and skills_root in p.parents), None)
        for n, line in enumerate(md.read_text(encoding="utf-8").splitlines(), 1):
            for m in SKILL_PATH.finditer(line):
                t = m.group(1).rstrip(".,;:)")
                if not t or t == "references/" or any(c in t for c in "<*{$#") or t.startswith(MAY_NOT_EXIST) or t.endswith(".lbug"):
                    continue
                target = (skill_dir / t) if t.startswith("references/") and skill_dir else (root / t)
                if not target.exists():
                    out.append(f"{md.relative_to(root)}:{n}: names {t}, which does not exist")
    return out


def harness_problems(root: Path, cfg: KhepriConfig) -> list[str]:
    return profile_problems(root, cfg) + skill_path_problems(root)
