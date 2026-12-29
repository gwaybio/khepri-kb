"""Repository scaffolder for Khepri-KB (`khepri init`)."""
from __future__ import annotations

import os
import re
import shutil
import stat
from pathlib import Path

from khepri.config import CONFIG_FILENAME, KhepriConfig, save_config
from khepri.upgrade import Output, Plan, apply_plan, load_manifest, make_plan
from khepri.templates import ASSETS_DIR, STATIC_DIR
from khepri.templates.agents import render_agent_gitconfig
from khepri.templates.harness import (
    SKILLS_REL,
    iter_agent_skill_files,
    iter_role_skill_files,
    render_agents_md,
    render_personas_rule,
    render_skills_json,
    render_skills_readme,
    render_soul,
)
from khepri.templates.governance import (
    render_assertion_contract,
    render_assertion_schema,
    render_claim_contract,
    render_claim_schema,
    render_design_md,
    render_edge_constraints,
    render_evidence_rubric,
    render_governance_readme,
    render_methods_md,
    render_node_schemas,
    render_question_schema,
    render_questions_readme,
)
from khepri.templates.repo_files import (
    github_automation_files,
    render_citation_cff,
    render_codeowners,
    render_gitignore,
    render_literature_notebook,
    render_processed_md,
    render_pyproject_toml,
    render_readme_md,
    render_site_template_html,
)
from khepri.templates.scripts import (
    render_claim_pipeline_workflow,
    render_enforce_coauthor_sh,
    render_eval_harness_workflow,
    render_new_worktree_sh,
    render_refuse_main_push_sh,
    render_sync_shared_checkout_sh,
)


_GENERATED_PROFILE_FILES = {"SOUL.md", "gitconfig"}

# Legacy snake_case directories renamed to kebab-case (moved on --refresh when unambiguous).
_LEGACY_DIRS = (("knowledge_graph", "knowledge-graph"),)


def _migrate_legacy_layout(root: Path, *, dry_run: bool = False) -> tuple[list[Path], list[str]]:
    """Move pre-kebab-case directories and the retired swarm_memory run log into place.

    Returns (moved paths, messages). Ambiguous cases (old and new both exist) are never merged
    automatically; they are reported for a human to resolve.
    """
    moved: list[Path] = []
    notes: list[str] = []
    verb = "would move" if dry_run else "moved"
    for old, new in _LEGACY_DIRS:
        src, dst = root / old, root / new
        if src.is_dir() and dst.exists():
            notes.append(f"Both {old}/ and {new}/ exist: not migrated. Merge {old}/ into {new}/ by hand "
                         f"(khepri only reads {new}/).")
        elif src.is_dir():
            notes.append(f"Layout migration: {verb} {old}/ -> {new}/ (update any custom scripts that use the old path).")
            if not dry_run:
                src.rename(dst)
                moved.append(dst)
    legacy_log = root / "swarm_memory" / "claim_pipeline_runs_log.jsonl"
    new_log = root / "logs" / "claim_pipeline_runs_log.jsonl"
    if legacy_log.is_file() and new_log.exists():
        notes.append("Both swarm_memory/claim_pipeline_runs_log.jsonl and logs/claim_pipeline_runs_log.jsonl "
                     "exist: not migrated. Append the old log to the new one by hand.")
    elif legacy_log.is_file():
        notes.append(f"Layout migration: {verb} swarm_memory/claim_pipeline_runs_log.jsonl -> logs/.")
        if not dry_run:
            new_log.parent.mkdir(parents=True, exist_ok=True)
            legacy_log.rename(new_log)
            moved.append(new_log)
    legacy_dir = root / "swarm_memory"
    if legacy_dir.is_dir():
        left = {f.name for f in legacy_dir.iterdir()} - {".gitkeep"}
        if not left or (dry_run and left <= {"claim_pipeline_runs_log.jsonl"}):
            notes.append(f"Retired swarm_memory/ {'would be' if dry_run else 'was'} removed (it held no other files).")
            if not dry_run:
                shutil.rmtree(legacy_dir)
        else:
            notes.append(f"swarm_memory/ (retired) still holds {sorted(left)}; kept. khepri no longer reads it.")
    return moved, notes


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


def pi_owned_files(cfg: KhepriConfig) -> list[tuple[str, str]]:
    """Files the PI edits after init (rendered once; never overwritten by --refresh)."""
    gov = "scientific-governance/scientific-claim-rules"
    return [
        ("pyproject.toml", render_pyproject_toml(cfg)),
        ("README.md", render_readme_md(cfg)),
        ("DESIGN.md", render_design_md(cfg)),
        ("METHODS.md", render_methods_md(cfg)),
        ("scientific-governance/README.md", render_governance_readme(cfg)),
        ("CITATION.cff", render_citation_cff(cfg)),
        (".gitignore", render_gitignore()),
        (f"{gov}/evidence_rubric.yaml", render_evidence_rubric(cfg)),
        (f"{gov}/edge_constraints.yaml", render_edge_constraints(cfg)),
        (f"{gov}/node_schemas.yaml", render_node_schemas(cfg)),
        ("literature/processed.md", render_processed_md(cfg)),
        ("literature/literature_analysis.ipynb", render_literature_notebook(cfg)),
        (".github/CODEOWNERS", render_codeowners(cfg)),
    ]


def khepri_owned_files(cfg: KhepriConfig) -> list[tuple[str, str]]:
    """Generated files khepri owns: rewritten on every --refresh (edit them in khepri-kb, not here)."""
    return [
        ("AGENTS.md", render_agents_md(cfg)),
        ("claims/schema.json", render_claim_schema(cfg)),
        ("assertions/schema.json", render_assertion_schema(cfg)),
        ("questions/schema.json", render_question_schema(cfg)),
        ("questions/README.md", render_questions_readme(cfg)),
        ("scientific-governance/scientific-claim-rules/claim_contract.yaml", render_claim_contract(cfg)),
        ("scientific-governance/scientific-claim-rules/assertion_contract.yaml", render_assertion_contract(cfg)),
        *github_automation_files(cfg),
        ("site/template.html", render_site_template_html(cfg)),
        (".agents/rules/khepri-personas.md", render_personas_rule(cfg)),
        (".agents/skills.json", render_skills_json(cfg)),
        ("scripts/new_worktree.sh", render_new_worktree_sh(cfg)),
        ("scripts/enforce_coauthor.sh", render_enforce_coauthor_sh(cfg)),
        ("scripts/refuse_main_push.sh", render_refuse_main_push_sh(cfg)),
        ("scripts/sync_shared_checkout.sh", render_sync_shared_checkout_sh(cfg)),
        ("scripts/workflows/claim_pipeline.py", render_claim_pipeline_workflow(cfg)),
        ("scripts/workflows/eval_harness.py", render_eval_harness_workflow(cfg)),
    ]


def khepri_owned_static() -> list[tuple[str, str, bool]]:
    """(static source, destination, executable) copied verbatim on init and every --refresh."""
    h = "scientific-governance/claim-validation-harness"
    return [
        ("claim-validation-harness/claim_validator.py", f"{h}/claim_validator.py", True),
        ("claim-validation-harness/assertion_validator.py", f"{h}/assertion_validator.py", True),
        ("claim-validation-harness/check_cited_pmids.py", f"{h}/check_cited_pmids.py", False),
        ("claim-validation-harness/check_biolink_mappings.py", f"{h}/check_biolink_mappings.py", False),
        ("claim-validation-harness/check_cypher.py", f"{h}/check_cypher.py", False),
        ("claim-validation-harness/test_claim_structure.py", f"{h}/test_claim_structure.py", False),
        ("claim-validation-harness/test_cli_file_filtering.py", f"{h}/test_cli_file_filtering.py", False),
        ("claim-validation-harness/test_curie_prefixes.py", f"{h}/test_curie_prefixes.py", False),
        ("claim-validation-harness/test_domain_range.py", f"{h}/test_domain_range.py", False),
        ("claim-validation-harness/test_outcome_representation.py", f"{h}/test_outcome_representation.py", False),
        ("claim-validation-harness/test_polarity_predicates.py", f"{h}/test_polarity_predicates.py", False),
        ("claim-validation-harness/test_related_nodes_unique.py", f"{h}/test_related_nodes_unique.py", False),
        ("claim-validation-harness/test_source_quote.py", f"{h}/test_source_quote.py", False),
        ("claim-validation-harness/test_source_tier.py", f"{h}/test_source_tier.py", False),
        ("claim-validation-harness/harness_fixtures.py", f"{h}/harness_fixtures.py", False),
        ("claim-validation-harness/fixtures/accepted_encodes.json", f"{h}/fixtures/accepted_encodes.json", False),
        ("claim-validation-harness/fixtures/accepted_activates.json", f"{h}/fixtures/accepted_activates.json", False),
        ("claim-validation-harness/fixtures/rejected_associated_with.json", f"{h}/fixtures/rejected_associated_with.json", False),
        ("tests/test_harness_integrity.py", "tests/test_harness_integrity.py", False),
        ("knowledge-graph/schema/constraints.cypher", "knowledge-graph/schema/constraints.cypher", False),
        ("knowledge-graph/schema/indexes.cypher", "knowledge-graph/schema/indexes.cypher", False),
        ("site/assets/style.css", "site/assets/style.css", False),
        ("site/assets/app.js", "site/assets/app.js", False),
    ]


def template_drift(cfg: KhepriConfig, root: Path) -> list[str]:
    """PI-owned files whose content differs from what the current khepri template would render."""
    out = []
    for rel, content in pi_owned_files(cfg):
        path = root / rel
        if not path.is_file() or path.read_text(encoding="utf-8") != content:
            out.append(rel)
    return out


def write_proposals(cfg: KhepriConfig, root: Path, rels: list[str]) -> list[Path]:
    """Write the current template for each drifting PI-owned file to .khepri/proposed/<path> to diff."""
    rendered = dict(pi_owned_files(cfg))
    return [_write_text(root / ".khepri" / "proposed" / rel, rendered[rel]) for rel in rels]


def _ensure_gitignore_lines(root: Path) -> list[Path]:
    """Append template .gitignore lines the repo lacks (keeps the PI's own lines and order)."""
    path = root / ".gitignore"
    have = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    missing = [ln for ln in render_gitignore().splitlines() if ln.strip() and ln not in have]
    if not missing:
        return []
    body = "\n".join(have).rstrip("\n")
    path.write_text((body + "\n\n" if body else "") + "# added by khepri init --refresh\n" + "\n".join(missing) + "\n",
                    encoding="utf-8")
    return [path]


def _ensure_backend_dependency(root: Path, cfg: KhepriConfig) -> list[Path]:
    """Add the [ladybug] extra to the khepri-kb dependency when the repo builds a LadybugDB graph."""
    path = root / "pyproject.toml"
    if "ladybug" not in cfg.project.graph_backends or not path.is_file():
        return []
    text = path.read_text(encoding="utf-8")
    new = re.sub(r'"khepri-kb(?=\s*(?:@|[<>=!~;"]))', '"khepri-kb[ladybug]', text, count=1)
    if new == text:
        return []
    path.write_text(new, encoding="utf-8")
    return [path]


def generated_outputs(cfg: KhepriConfig) -> list[Output]:
    """Every file khepri generates for this config, with its owner (see khepri.upgrade)."""
    outs: dict[str, Output] = {}

    def add(rel: str, data: str | bytes, owner: str, executable: bool = False) -> None:
        raw = data.encode("utf-8") if isinstance(data, str) else data
        outs[rel] = Output(rel, raw, owner, executable)

    for rel, content in pi_owned_files(cfg):
        add(rel, content, "pi")
    for rel, content in khepri_owned_files(cfg):
        add(rel, content, "khepri", rel.endswith(".sh"))
    for rel_src, rel_dst, executable in khepri_owned_static():
        add(rel_dst, (STATIC_DIR / rel_src).read_bytes(), "khepri", executable)
    skills_root = SKILLS_REL
    add(str(skills_root / "README.md"), render_skills_readme(cfg), "khepri")
    for agent in cfg.ordered_agents():
        pdir = Path(".hermes") / "profiles" / agent.handle
        add(str(pdir / "SOUL.md"), render_soul(agent.role, cfg), "khepri")
        add(str(pdir / "gitconfig"), render_agent_gitconfig(agent, cfg), "khepri")
        for rel, text in iter_role_skill_files(agent.role, cfg):
            add(str(rel), text, "khepri")
        for rel, text in iter_agent_skill_files(agent.role, cfg):
            add(str(rel), text, "khepri")
    return list(outs.values())


def _write_bytes(path: Path, data: bytes, executable: bool) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    if executable:
        os.chmod(path, path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def plan_refresh(cfg: KhepriConfig, root: Path, *, force: bool = False) -> Plan:
    """Dry-run the refresh: what would be created, updated, kept, removed, and why (nothing written)."""
    root = root.resolve()
    _, notes = _migrate_legacy_layout(root, dry_run=True)
    if not cfg.project.graph_backend_explicit:
        notes.append("khepri.yaml has no project.graph_backend: this repo now uses the default, LadybugDB "
                     "(`khepri build-graph` writes knowledge-graph/<slug>.lbug; `uv sync --extra ladybug`). "
                     "If you rely on a Neo4j server, set `graph_backend: neo4j` (or `both`) before refreshing; "
                     "set it explicitly either way to silence this warning.")
    renames = {f"{new}/": f"{old}/" for old, new in _LEGACY_DIRS if (root / old).is_dir() and not (root / new).exists()}
    plan = make_plan(root, generated_outputs(cfg), force=force, notes=notes, renames=renames)
    # Role skills are generated and read-only. Without a manifest, files there that khepri no
    # longer generates (e.g. a renamed skill) are removed; with one, make_plan handles them.
    role_dir = root / SKILLS_REL / "role_skills"
    if load_manifest(root) is None and role_dir.is_dir():
        generated = {o.rel for o in generated_outputs(cfg)}
        for f in sorted(p for p in role_dir.rglob("*") if p.is_file()):
            rel = str(f.relative_to(root))
            if rel not in generated:
                plan.actions.append(("remove (no longer generated)", rel))
                plan.removals.append(rel)
    profiles = root / ".hermes" / "profiles"
    handles = {a.handle for a in cfg.ordered_agents()}
    if profiles.is_dir():
        for stale in sorted(d for d in profiles.iterdir() if d.is_dir() and d.name not in handles):
            names = {f.name for f in stale.iterdir()}
            if names <= _GENERATED_PROFILE_FILES:
                for n in sorted(names):
                    rel = f".hermes/profiles/{stale.name}/{n}"
                    if rel not in plan.removals:
                        plan.actions.append(("remove (no longer generated)", rel))
                        plan.removals.append(rel)
            else:
                plan.warnings.append(f".hermes/profiles/{stale.name}/ belongs to no role in khepri.yaml but holds "
                                     f"non-generated files; kept.")
    if plan.drift:
        plan.warnings.append(f"{len(plan.drift)} PI-owned file(s) differ from the current template and were kept; "
                             "use --propose to write the templates to .khepri/proposed/ and diff them.")
    return plan


def scaffold_repo(
    cfg: KhepriConfig,
    target_dir: Path,
    *,
    refresh: bool = False,
    force: bool = False,
    plan: Plan | None = None,
) -> list[Path]:
    """Scaffold a complete disease knowledge base repository into `target_dir`.

    `refresh=False` (``khepri init``) writes every generated file plus khepri.yaml and seed files.
    `refresh=True` (``khepri init --refresh``) runs the manifest-driven upgrade in
    `khepri.upgrade` (see its docstring for the rules), migrates legacy layouts and creates
    missing folders; it raises `RefreshBlocked` when the plan has blockers. Claims, seeds,
    literature records, agent skills and any non-generated file are never touched.
    """
    root = target_dir.resolve()
    root.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    if not refresh:
        written.append(save_config(cfg, root / CONFIG_FILENAME))
        logo_src = ASSETS_DIR / "logo.png"
        if logo_src.is_file():
            logo_dst = root / "docs" / "logo.png"
            logo_dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(logo_src, logo_dst)
            written.append(logo_dst)
        for keep in ("scientific-governance/approved-graph-snapshots", "scientific-governance/required-graph-assertions"):
            written.append(_write_text(root / keep / ".gitkeep", ""))
        written.append(_write_text(root / "knowledge-graph" / "seeds" / "entity_names.csv", "id,name\n"))
        plan = make_plan(root, generated_outputs(cfg), force=True)
        written.extend(apply_plan(plan, _write_bytes))
    else:
        plan = plan or plan_refresh(cfg, root, force=force)
        if plan.blockers:
            raise RefreshBlocked(plan)
        written.extend(_migrate_legacy_layout(root)[0])
        written.extend(apply_plan(plan, _write_bytes))
        # PI-owned files that were kept get the minimal additive fixes only.
        written.extend(_ensure_gitignore_lines(root))
        written.extend(_ensure_backend_dependency(root, cfg))

    # Claim, assertion, question, run-log and agent-skill dirs: created when missing, never overwritten.
    for keep in (
        "claims/pending",
        "claims/secondary",
        "claims/accepted",
        "claims/rejected",
        "assertions/pending",
        "assertions/accepted/established",
        "assertions/accepted/supported",
        "assertions/accepted/conflicting",
        "assertions/accepted/refuted",
        "assertions/accepted/insufficient",
        "assertions/rejected",
        "questions",
        "logs",
    ):
        gk = root / keep / ".gitkeep"
        if not gk.exists():
            written.append(_write_text(gk, ""))
    for agent in cfg.ordered_agents():
        keep = root / SKILLS_REL / "agent_skills" / agent.handle / ".gitkeep"
        if not keep.parent.exists():
            written.append(_write_text(keep, ""))
    return written


class RefreshBlocked(RuntimeError):
    def __init__(self, plan: Plan) -> None:
        super().__init__("; ".join(plan.blockers))
        self.plan = plan
