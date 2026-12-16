"""Repository scaffolder for Khepri-KB (`khepri init`)."""
from __future__ import annotations

import os
import shutil
import stat
from pathlib import Path

from khepri.config import CONFIG_FILENAME, KhepriConfig, save_config
from khepri.templates import ASSETS_DIR, STATIC_DIR
from khepri.templates.agents import (
    render_agent_gitconfig,
    render_agent_skill,
    render_agent_soul,
    render_antigravity_personas_rule,
    render_antigravity_skills_json,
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
    render_agents_md,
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

    When `refresh=True`, regenerates agent profiles, skills, hooks, workflow,
    issue template, `AGENTS.md`, `claims/schema.json`, and `claim_contract.yaml`
    without touching existing claims, literature records, or `README.md`.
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

        # Claim directories
        for folder in ("pending", "accepted", "rejected"):
            written.append(_write_text(root / "claims" / folder / ".gitkeep", ""))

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

        # Validation harness scripts
        harness = root / "scientific-governance" / "claim-validation-harness"
        written.append(
            _copy_static("claim-validation-harness/claim_validator.py", harness / "claim_validator.py", executable=True)
        )
        for script_name in ("check_cited_pmids.py", "check_biolink_mappings.py", "check_cypher.py"):
            written.append(
                _copy_static(f"claim-validation-harness/{script_name}", harness / script_name)
            )

        # Knowledge graph schema & seeds skeleton
        written.append(
            _copy_static(
                "knowledge_graph/schema/constraints.cypher",
                root / "knowledge_graph" / "schema" / "constraints.cypher",
            )
        )
        written.append(
            _copy_static(
                "knowledge_graph/schema/indexes.cypher",
                root / "knowledge_graph" / "schema" / "indexes.cypher",
            )
        )
        written.append(
            _write_text(root / "knowledge_graph" / "seeds" / "entity_names.csv", "id,name\n")
        )

        # Literature tracking & notebook
        written.append(_write_text(root / "literature" / "processed.md", render_processed_md(cfg)))
        written.append(
            _write_text(root / "literature" / "literature_analysis.ipynb", render_literature_notebook(cfg))
        )
        written.append(_write_text(root / "swarm_memory" / ".gitkeep", ""))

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

    # Always rendered (both initial init and --refresh so agent renames propagate cleanly)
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

    # Regenerate agent profiles and role skills cleanly (removing stale handles on --refresh)
    profiles_dir = root / ".hermes" / "profiles"
    skills_dir = root / ".hermes" / "agentic_harness" / "skills" / "role_skills"
    if refresh:
        if profiles_dir.is_dir():
            shutil.rmtree(profiles_dir)
        if skills_dir.is_dir():
            shutil.rmtree(skills_dir)

    for agent in cfg.ordered_agents():
        pdir = profiles_dir / agent.handle
        written.append(_write_text(pdir / "SOUL.md", render_agent_soul(agent, cfg)))
        written.append(_write_text(pdir / "gitconfig", render_agent_gitconfig(agent, cfg)))
        sdir = skills_dir / agent.handle
        written.append(_write_text(sdir / "SKILL.md", render_agent_skill(agent, cfg)))

    # Antigravity rules & skill registry
    written.append(
        _write_text(
            root / ".agents" / "rules" / "khepri-personas.md",
            render_antigravity_personas_rule(cfg),
        )
    )
    written.append(
        _write_text(root / ".agents" / "skills.json", render_antigravity_skills_json(cfg))
    )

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
