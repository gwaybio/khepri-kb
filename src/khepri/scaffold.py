"""Repository scaffolder for Khepri-KB (`khepri init`)."""
from __future__ import annotations

import os
import shutil
import stat
from pathlib import Path

from khepri.config import CONFIG_FILENAME, KhepriConfig, save_config
from khepri.templates import ASSETS_DIR, STATIC_DIR
from khepri.templates.agents import render_agent_gitconfig
from khepri.templates.harness import (
    SKILLS_REL,
    iter_role_skill_files,
    render_agents_md,
    render_personas_rule,
    render_skills_json,
    render_skills_readme,
    render_soul,
)
from khepri.templates.governance import (
    render_claim_contract,
    render_claim_schema,
    render_design_md,
    render_edge_constraints,
    render_evidence_rubric,
    render_methods_md,
    render_node_schemas,
)
from khepri.templates.repo_files import (
    render_citation_cff,
    render_codeowners,
    render_gitignore,
    render_issue_template_paper_read,
    render_literature_notebook,
    render_processed_md,
    render_pyproject_toml,
    render_readme_md,
    render_site_template_html,
    render_workflow_biolink,
    render_workflow_ci,
    render_workflow_cited_pmids,
    render_workflow_pages,
    render_workflow_update_stats,
)
from khepri.templates.scripts import (
    render_claim_pipeline_workflow,
    render_enforce_coauthor_sh,
    render_new_worktree_sh,
    render_refuse_main_push_sh,
    render_sync_shared_checkout_sh,
)


_GENERATED_PROFILE_FILES = {"SOUL.md", "gitconfig"}

# Legacy snake_case directories renamed to kebab-case (moved on --refresh when unambiguous).
_LEGACY_DIRS = (("knowledge_graph", "knowledge-graph"),)


def _migrate_legacy_layout(root: Path) -> list[Path]:
    """Move pre-kebab-case directories and the retired swarm_memory run log into place."""
    moved: list[Path] = []
    for old, new in _LEGACY_DIRS:
        src, dst = root / old, root / new
        if src.is_dir() and not dst.exists():
            src.rename(dst)
            moved.append(dst)
    legacy_log = root / "swarm_memory" / "claim_pipeline_runs_log.jsonl"
    new_log = root / "logs" / "claim_pipeline_runs_log.jsonl"
    if legacy_log.is_file() and not new_log.exists():
        new_log.parent.mkdir(parents=True, exist_ok=True)
        legacy_log.rename(new_log)
        moved.append(new_log)
    legacy_dir = root / "swarm_memory"
    if legacy_dir.is_dir() and {f.name for f in legacy_dir.iterdir()} <= {".gitkeep"}:
        shutil.rmtree(legacy_dir)
    return moved


def _write_text(path: Path, content: str, *, executable: bool = False) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    if executable:
        mode = path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH
        os.chmod(path, mode)
    return path


def _copy_static(rel_src: str, dest: Path, *, executable: bool = False) -> Path:
    src = STATIC_DIR / rel_src
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dest)
    if executable:
        mode = dest.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH
        os.chmod(dest, mode)
    return dest


def scaffold_repo(
    cfg: KhepriConfig,
    target_dir: Path,
    *,
    refresh: bool = False,
) -> list[Path]:
    """Scaffold a complete disease knowledge base repository into `target_dir`.

    When `refresh=True`, regenerates the agentic harness (`AGENTS.md`, souls, role skills, skills
    README, `.agents/` bridges), hooks and workflow scripts, the paper issue template,
    `claims/schema.json`, `claim_contract.yaml` and the claim-validation harness scripts, moves
    legacy snake_case directories to kebab-case, and creates missing claim folders, without touching
    existing claims, agent skills, literature records, or `README.md`.
    """
    root = target_dir.resolve()
    root.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    if not refresh:
        # Configuration
        written.append(save_config(cfg, root / CONFIG_FILENAME))

        # Core root docs & packaging (Option A: thin dependency on khepri-kb)
        written.append(_write_text(root / "pyproject.toml", render_pyproject_toml(cfg)))
        written.append(_write_text(root / "README.md", render_readme_md(cfg)))
        written.append(_write_text(root / "DESIGN.md", render_design_md(cfg)))
        written.append(_write_text(root / "METHODS.md", render_methods_md(cfg)))
        written.append(_write_text(root / "CITATION.cff", render_citation_cff(cfg)))
        written.append(_write_text(root / ".gitignore", render_gitignore()))

        # Logo asset
        logo_src = ASSETS_DIR / "logo.png"
        if logo_src.is_file():
            logo_dst = root / "docs" / "logo.png"
            logo_dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(logo_src, logo_dst)
            written.append(logo_dst)

        # Scientific governance specs (initial write)
        gov_rules = root / "scientific-governance" / "scientific-claim-rules"
        written.append(_write_text(gov_rules / "evidence_rubric.yaml", render_evidence_rubric(cfg)))
        written.append(_write_text(gov_rules / "edge_constraints.yaml", render_edge_constraints(cfg)))
        written.append(_write_text(gov_rules / "node_schemas.yaml", render_node_schemas(cfg)))
        written.append(
            _write_text(root / "scientific-governance" / "approved-graph-snapshots" / ".gitkeep", "")
        )
        written.append(
            _write_text(root / "scientific-governance" / "required-graph-assertions" / ".gitkeep", "")
        )

        # Knowledge graph schema & seeds skeleton
        written.append(
            _copy_static(
                "knowledge-graph/schema/constraints.cypher",
                root / "knowledge-graph" / "schema" / "constraints.cypher",
            )
        )
        written.append(
            _copy_static(
                "knowledge-graph/schema/indexes.cypher",
                root / "knowledge-graph" / "schema" / "indexes.cypher",
            )
        )
        written.append(
            _write_text(root / "knowledge-graph" / "seeds" / "entity_names.csv", "id,name\n")
        )

        # Literature tracking & notebook
        written.append(_write_text(root / "literature" / "processed.md", render_processed_md(cfg)))
        written.append(
            _write_text(root / "literature" / "literature_analysis.ipynb", render_literature_notebook(cfg))
        )

        # GitHub Pages site template & assets
        written.append(_write_text(root / "site" / "template.html", render_site_template_html(cfg)))
        written.append(_copy_static("site/assets/style.css", root / "site" / "assets" / "style.css"))
        written.append(_copy_static("site/assets/app.js", root / "site" / "assets" / "app.js"))

        # GitHub Actions & CODEOWNERS
        written.append(_write_text(root / ".github" / "CODEOWNERS", render_codeowners(cfg)))
        wf = root / ".github" / "workflows"
        written.append(_write_text(wf / "ci.yml", render_workflow_ci()))
        written.append(_write_text(wf / "update-stats.yml", render_workflow_update_stats()))
        written.append(_write_text(wf / "pages.yml", render_workflow_pages()))
        written.append(_write_text(wf / "cited-pmids.yml", render_workflow_cited_pmids()))
        written.append(_write_text(wf / "biolink-mappings.yml", render_workflow_biolink()))

    # Always rendered (both initial init and --refresh so agent renames and harness updates propagate)
    if refresh:
        written.extend(_migrate_legacy_layout(root))

    # Claim folders and run-log dir (created when missing, e.g. claims/secondary/ in older repos)
    for keep in ("claims/pending", "claims/secondary", "claims/accepted", "claims/rejected", "logs"):
        gk = root / keep / ".gitkeep"
        if not gk.exists():
            written.append(_write_text(gk, ""))

    # Validation harness scripts are khepri-owned code (protected by PR in the disease repo),
    # so they are refreshed too; disease-specific rules live in the governance YAMLs.
    harness = root / "scientific-governance" / "claim-validation-harness"
    written.append(
        _copy_static("claim-validation-harness/claim_validator.py", harness / "claim_validator.py", executable=True)
    )
    for script_name in ("check_cited_pmids.py", "check_biolink_mappings.py", "check_cypher.py"):
        written.append(_copy_static(f"claim-validation-harness/{script_name}", harness / script_name))

    # Harness integrity tests (khepri-owned; refreshed with the harness they check)
    written.append(_copy_static("tests/test_harness_integrity.py", root / "tests" / "test_harness_integrity.py"))

    written.append(_write_text(root / "AGENTS.md", render_agents_md(cfg)))
    written.append(_write_text(root / "claims" / "schema.json", render_claim_schema(cfg)))
    written.append(
        _write_text(
            root / "scientific-governance" / "scientific-claim-rules" / "claim_contract.yaml",
            render_claim_contract(cfg),
        )
    )
    written.append(
        _write_text(
            root / ".github" / "ISSUE_TEMPLATE" / "paper_read.yml",
            render_issue_template_paper_read(cfg),
        )
    )

    # Agentic harness: souls, role skills (+ references), skills README, runtime bridges.
    # Role skills are generated and read-only, so they are rebuilt from scratch. Profile dirs may
    # also hold runtime files (e.g. an agent runtime's own config), so only generated files are rewritten
    # and a stale handle's dir is removed only when it holds nothing but generated files.
    profiles_dir = root / ".hermes" / "profiles"
    skills_root = root / SKILLS_REL
    role_skills_dir = skills_root / "role_skills"
    handles = {a.handle for a in cfg.ordered_agents()}
    if refresh:
        if role_skills_dir.is_dir():
            shutil.rmtree(role_skills_dir)
        if profiles_dir.is_dir():
            for stale in sorted(d for d in profiles_dir.iterdir() if d.is_dir() and d.name not in handles):
                if {f.name for f in stale.iterdir()} <= _GENERATED_PROFILE_FILES:
                    shutil.rmtree(stale)

    written.append(_write_text(skills_root / "README.md", render_skills_readme(cfg)))
    for agent in cfg.ordered_agents():
        pdir = profiles_dir / agent.handle
        written.append(_write_text(pdir / "SOUL.md", render_soul(agent.role, cfg)))
        written.append(_write_text(pdir / "gitconfig", render_agent_gitconfig(agent, cfg)))
        for rel, text in iter_role_skill_files(agent.role, cfg):
            written.append(_write_text(root / rel, text))
        # Agent skills are written by the agent itself; create the folder, never overwrite it.
        keep = skills_root / "agent_skills" / agent.handle / ".gitkeep"
        if not keep.parent.exists():
            written.append(_write_text(keep, ""))

    # Bridges for other agent runtimes (rules + skill registry)
    written.append(_write_text(root / ".agents" / "rules" / "khepri-personas.md", render_personas_rule(cfg)))
    written.append(_write_text(root / ".agents" / "skills.json", render_skills_json(cfg)))

    # Git hooks & workflow scripts
    scripts_dir = root / "scripts"
    written.append(
        _write_text(scripts_dir / "new_worktree.sh", render_new_worktree_sh(cfg), executable=True)
    )
    written.append(
        _write_text(
            scripts_dir / "enforce_coauthor.sh", render_enforce_coauthor_sh(cfg), executable=True
        )
    )
    written.append(
        _write_text(
            scripts_dir / "refuse_main_push.sh", render_refuse_main_push_sh(cfg), executable=True
        )
    )
    written.append(
        _write_text(
            scripts_dir / "sync_shared_checkout.sh",
            render_sync_shared_checkout_sh(cfg),
            executable=True,
        )
    )
    written.append(
        _write_text(
            scripts_dir / "workflows" / "claim_pipeline.py",
            render_claim_pipeline_workflow(cfg),
        )
    )

    return written
