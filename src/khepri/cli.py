"""Command-line interface for Khepri-KB (`khepri`)."""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from khepri import __version__
from khepri.config import (
    CONFIG_FILENAME,
    DiseaseConfig,
    KhepriConfig,
    ProjectConfig,
    find_repo_root,
    load_config,
)
from khepri.core.graph_builder import run_build_graph
from khepri.core.harness_checks import harness_problems
from khepri.core.ids import generate_pending_id, reserve_claim_id, reserve_rejection_id
from khepri.core.lookups import search_pmid, verify_pmid
from khepri.core.pages import build_site
from khepri.core.plots import generate_all_literature_plots
from khepri.core.queue import (
    DEFAULT_RUN_LOG_REL,
    append_run_log,
    dedup_pmids,
    fetch_github_issues,
    list_ready_issues,
    log_run_and_push,
    push_worktree,
    queue_cited_pmids,
    record_processed,
)
from khepri.core.stats import collect_stats, update_readme_stats
from khepri.core.validator import run_repo_validation
from khepri.scaffold import scaffold_repo


def _resolve_root(raw: Path | None) -> Path:
    return raw.resolve() if raw is not None else find_repo_root()


def _cmd_init(ns: argparse.Namespace) -> int:
    target = ns.target_dir.resolve()
    if ns.refresh:
        cfg_path = ns.config.resolve() if ns.config else (target / CONFIG_FILENAME)
        if not cfg_path.is_file():
            print(f"ERROR: --refresh requires an existing {cfg_path}", file=sys.stderr)
            return 1
        cfg = load_config(cfg_path)
        from khepri.scaffold import RefreshBlocked, plan_refresh, write_proposals
        from khepri.upgrade import format_plan, resolve_interactively

        plan = plan_refresh(cfg, target, force=ns.force)
        print(format_plan(plan, verbose=ns.verbose))
        interactive = not ns.no_input and not ns.dry_run and sys.stdin.isatty() and sys.stdout.isatty()
        if interactive and plan.decisions:
            def _ask(prompt: str) -> str:
                try:
                    return input(prompt)
                except EOFError:
                    return "q"

            if not resolve_interactively(plan, _ask, print):
                print("Refresh aborted; nothing was written.", file=sys.stderr)
                return 1
        if plan.blockers:
            print(f"Refresh blocked ({len(plan.blockers)} problem(s)); nothing was written. Run it in a terminal "
                  "to review each file's diff and choose, or pass --force.", file=sys.stderr)
            return 1
        if ns.dry_run:
            print("Dry run: nothing was written.")
            return 0
        try:
            scaffold_repo(cfg, target, refresh=True, force=ns.force, plan=plan)
        except RefreshBlocked as exc:  # pragma: no cover - plan was checked above
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1
        changed = sorted({o.rel for o in plan.writes} | set(plan.removals))
        print(f"\nRefreshed {target}: {len(changed)} file(s) changed"
              + (f", {len(plan.backups)} backed up to .khepri/backup/" if plan.backups else "") + ":")
        for rel in changed:
            print(f"  {'removed ' if rel in plan.removals else ''}{rel}")
        if plan.drift and ns.propose:
            proposed = write_proposals(cfg, target, plan.drift)
            print(f"Wrote {len(proposed)} proposal(s) under .khepri/proposed/; e.g. "
                  f"`diff -u {plan.drift[0]} .khepri/proposed/{plan.drift[0]}`")
        if not ns.no_doctor:
            print("\n== khepri doctor ==")
            if _cmd_doctor(argparse.Namespace(repo_root=target)) != 0:
                print("Refresh finished, but `khepri doctor` reported problems (above); fix them before committing.")
        print("\nNext: review `git diff`, run `uv run pytest -q`, then commit (including .khepri/manifest.json).")
        return 0

    if ns.config:
        cfg = load_config(ns.config.resolve())
    else:
        missing = [
            flag
            for flag, val in (
                ("--slug", ns.slug),
                ("--disease", ns.disease),
                ("--short-name", ns.short_name),
                ("--repo", ns.repo),
                ("--pi-name", ns.pi_name),
                ("--pi-email", ns.pi_email),
                ("--pi-github", ns.pi_github),
            )
            if not val
        ]
        if missing:
            print(
                f"ERROR: provide --config <khepri.yaml> or all required flags: {', '.join(missing)}",
                file=sys.stderr,
            )
            return 2
        cfg = KhepriConfig(
            project=ProjectConfig(
                slug=ns.slug,
                github_repo=ns.repo,
                pi_name=ns.pi_name,
                pi_email=ns.pi_email,
                pi_github=ns.pi_github,
                khepri_spec=ns.khepri_spec or ProjectConfig.khepri_spec,
                graph_backend=ns.graph_backend,
            ),
            disease=DiseaseConfig(
                name=ns.disease,
                short_name=ns.short_name,
                mondo_id=ns.mondo or "",
                omim_id=ns.omim or "",
                summary=ns.summary or "",
                core_genes=list(ns.genes or []),
                seed_pmids=list(ns.seed_pmids or []),
            ),
        )

    written = scaffold_repo(cfg, target, refresh=False)
    print(f"Scaffolded Khepri-KB repository '{cfg.project.slug}' ({len(written)} files) -> {target}")
    return 0


def _cmd_github_setup(ns: argparse.Namespace) -> int:
    root = _resolve_root(ns.repo_root)
    cfg = load_config(root)

    labels: list[tuple[str, str, str]] = [
        ("paper", "0e8a16", "Primary or review literature item in the reading queue"),
        ("question", "1d76db", "Scientific question for Assertion synthesis"),
        ("pending", "fbca04", "Awaiting processing or curation"),
        ("ready", "1d76db", "Full text confirmed ready for extraction"),
        ("review", "5319e7", "Review or guideline paper (queue cited primary studies)"),
        ("blocked", "d93f0b", "Blocked pending full text or human review"),
        ("governance", "b60205", "Scientific governance / schema change (PI review required)"),
        ("harness", "006b75", "Agentic harness / workflow change"),
        ("infrastructure", "c5def5", "CI, tooling and dependency infrastructure"),
        ("dependencies", "0366d6", "Dependency updates (dependabot)"),
    ]
    for a in cfg.ordered_agents():
        labels.append((a.handle, "2ea885", f"{a.name} ({a.role})"))

    if ns.dry_run:
        print(json.dumps([{"name": n, "color": c, "description": d} for n, c, d in labels], indent=2))
        return 0

    for name, color, desc in labels:
        subprocess.run(
            [
                "gh", "label", "create", name,
                "--repo", cfg.project.github_repo,
                "--color", color,
                "--description", desc,
                "--force",
            ],
            cwd=root,
            check=True,
        )
    print(f"Configured {len(labels)} GitHub labels on {cfg.project.github_repo}")
    return 0


def _cmd_seed(ns: argparse.Namespace) -> int:
    root = _resolve_root(ns.repo_root)
    cfg = load_config(root)
    pmids = list(ns.pmids or cfg.disease.seed_pmids)
    if not pmids:
        print("ERROR: supply --pmids or configure disease.seed_pmids in khepri.yaml", file=sys.stderr)
        return 2
    issues = (
        None
        if ns.offline
        else fetch_github_issues(root, state="all", limit=10000, issues_json=ns.issues_json)
    )
    result = queue_cited_pmids(
        pmids=pmids,
        repo_root=root,
        cfg=cfg,
        max_new=ns.max_new,
        oa_only=ns.oa_only,
        require_in_scope=ns.scope_check,
        dry_run=ns.dry_run,
        issues=issues,
        fetch=not ns.no_fetch,
    )
    print(json.dumps(result, indent=2))
    return 0


def _cmd_doctor(ns: argparse.Namespace) -> int:
    root = _resolve_root(ns.repo_root)
    checks: list[tuple[str, bool, str]] = []

    cfg_path = root / CONFIG_FILENAME
    try:
        cfg = load_config(root)
        checks.append(("khepri.yaml valid", True, f"{cfg.project.slug} ({cfg.disease.short_name})"))
    except Exception as exc:
        checks.append(("khepri.yaml valid", False, str(exc)))
        cfg = None

    required_paths = [
        "claims/schema.json",
        "assertions/schema.json",
        "questions/schema.json",
        "scientific-governance/scientific-claim-rules/claim_contract.yaml",
        "scientific-governance/scientific-claim-rules/assertion_contract.yaml",
        "scientific-governance/scientific-claim-rules/edge_constraints.yaml",
        "scientific-governance/scientific-claim-rules/evidence_rubric.yaml",
        "scientific-governance/scientific-claim-rules/node_schemas.yaml",
        "scientific-governance/claim-validation-harness/claim_validator.py",
        "scientific-governance/claim-validation-harness/assertion_validator.py",
        "AGENTS.md",
        "README.md",
        "scripts/new_worktree.sh",
        "scripts/enforce_coauthor.sh",
        "scripts/refuse_main_push.sh",
    ]
    missing = [p for p in required_paths if not (root / p).is_file()]
    checks.append(("required harness files present", not missing, "missing: " + ", ".join(missing) if missing else "all present"))

    if cfg is not None:
        missing_profiles = [
            a.handle
            for a in cfg.ordered_agents()
            if not (root / ".hermes" / "profiles" / a.handle / "SOUL.md").is_file()
        ]
        checks.append(
            (
                "agent profiles match khepri.yaml",
                not missing_profiles,
                "missing: " + ", ".join(missing_profiles) if missing_profiles else f"{len(cfg.agents)} roles synced",
            )
        )

        hp = harness_problems(root, cfg)
        checks.append(("agentic harness consistent", not hp, "; ".join(hp[:5]) + (" ..." if len(hp) > 5 else "") if hp else "profiles, identities, role skills, skill paths"))

        from khepri.upgrade import edited_owned_files, load_manifest

        edited = edited_owned_files(root)
        if edited is None:
            checks.append(("refresh manifest present", False, "no .khepri/manifest.json; run `khepri init . --refresh`"))
        else:
            made_by = load_manifest(root).get("khepri_version", "?")
            checks.append((
                "khepri-owned files unedited",
                not edited,
                f"{len(edited)} edited (next refresh blocks): " + ", ".join(edited[:5]) if edited
                else f"manifest from khepri {made_by}",
            ))

        if "ladybug" in cfg.project.graph_backends:
            import importlib.util

            has_lb = importlib.util.find_spec("ladybug") is not None
            checks.append(("ladybug backend installed", has_lb, "ok" if has_lb else "run `uv sync --extra ladybug`"))

    val = run_repo_validation(root)
    checks.append(("claim validation & folder invariants", val["ok"], f"{val['folder_errors']}"))

    checks.append(("uv available on PATH", shutil.which("uv") is not None, shutil.which("uv") or "not found"))
    checks.append(("git available on PATH", shutil.which("git") is not None, shutil.which("git") or "not found"))

    all_ok = True
    for label, ok, detail in checks:
        status = "PASS" if ok else "FAIL"
        print(f"  [{status}] {label}: {detail}")
        if not ok:
            all_ok = False
    return 0 if all_ok else 1


def _cmd_validate(ns: argparse.Namespace) -> int:
    root = _resolve_root(ns.repo_root)
    files = [f if f.is_absolute() else (Path.cwd() / f) for f in (ns.files or [])]
    if ns.files is not None and not files:
        print("No claim files given; nothing to validate.")
        return 0
    res = run_repo_validation(root, files=files or None)
    if res.get("validator_output"):
        print(res["validator_output"])
    for err in res["folder_errors"]:
        print(f"FOLDER ERROR: {err}", file=sys.stderr)
    return 0 if res["ok"] else 1


def _cmd_stats(ns: argparse.Namespace) -> int:
    root = _resolve_root(ns.repo_root)
    cfg = _try_config(root)
    if ns.dry_run:
        print(json.dumps(collect_stats(root, cfg, fetch=not ns.no_fetch), indent=2))
        return 0
    stats = update_readme_stats(root, cfg, fetch=not ns.no_fetch)
    print(json.dumps(stats, indent=2))
    return 0


def _cmd_plots(ns: argparse.Namespace) -> int:
    root = _resolve_root(ns.repo_root)
    cfg = load_config(root)
    only = getattr(ns, "only", "all") or "all"
    run_lit = only in ("all", "literature")
    run_graph = (only in ("all", "graph")) and not ns.no_graph
    run_scope = (only in ("all", "scope-drift")) and not ns.no_scope_drift
    summary = generate_all_literature_plots(
        root, cfg, fetch_missing=not ns.no_fetch, literature=run_lit, graph=run_graph,
        scope_drift=run_scope, scope_drift_git_ref=ns.git_ref,
    )
    print(json.dumps(summary, indent=2))
    err = (summary.get("scope_drift") or {}).get("error") if isinstance(summary.get("scope_drift"), dict) else None
    if err:
        print(f"::warning::scope-drift figure not updated: {err}")
    return 0


def _cmd_pages(ns: argparse.Namespace) -> int:
    root = _resolve_root(ns.repo_root)
    cfg = load_config(root)
    out_dir = ns.output.resolve() if ns.output else (root / "_site")
    index_path = build_site(root, cfg, output_dir=out_dir, hairball_gif=ns.hairball_gif,
                            render_hairball_gif=ns.hairball_3d)
    print(f"Built GitHub Pages site -> {index_path}")
    return 0


def _cmd_ids(ns: argparse.Namespace) -> int:
    from khepri.core.ids import accept_claim, reject_claim, resurrect_claim

    if ns.id_action == "pending":
        print(generate_pending_id())
        return 0
    root = _resolve_root(ns.repo_root)
    if ns.id_action == "accept":
        print(accept_claim(ns.target, curated_by=ns.by, curation_date=ns.date, repo_root=root))
    elif ns.id_action == "reject":
        if not ns.rejection_class:
            print("ERROR: reject needs --class structural|biological", file=sys.stderr)
            return 2
        print(reject_claim(ns.target, rejection_class=ns.rejection_class, reason=ns.reason or "",
                           curated_by=ns.by, curation_date=ns.date, repo_root=root))
    elif ns.id_action == "resurrect":
        print(resurrect_claim(ns.target, reason=ns.reason or "", curated_by=ns.by, curation_date=ns.date, repo_root=root))
    else:
        return 2
    return 0

def _cmd_queue(ns: argparse.Namespace) -> int:
    root = _resolve_root(ns.repo_root)
    cfg = load_config(root)

    if ns.queue_cmd == "list-ready":
        ext = cfg.agent("extractor")
        issues = fetch_github_issues(
            root, state="open", label=ext.handle, limit=10000, issues_json=ns.issues_json
        )
        res = list_ready_issues(
            root,
            cfg,
            issues,
            limit=ns.limit,
            oa_only=not ns.include_non_oa,
            include_reviews=not ns.primary_only,
            only_issues=set(ns.issues) if ns.issues else None,
            fetch=not ns.no_fetch,
        )
        print(json.dumps(res, indent=2))
        return 0

    if ns.queue_cmd == "dedup-check":
        issues = (
            None
            if ns.offline
            else fetch_github_issues(root, state="all", limit=10000, issues_json=ns.issues_json)
        )
        res = dedup_pmids(ns.pmids, repo_root=root, issues=issues, fetch=not ns.no_fetch)
        print(json.dumps(res, indent=2))
        return 0

    if ns.queue_cmd == "rescue-paywalled":
        from khepri.core.queue import rescue_paywalled_issues

        issues = fetch_github_issues(root, state="open", label=cfg.agent("extractor").handle, limit=10000,
                                     issues_json=ns.issues_json)
        res = rescue_paywalled_issues(root, cfg, issues, limit=ns.limit, apply=ns.apply and not ns.dry_run,
                                      pace_seconds=ns.pace_seconds, fetch=not ns.no_fetch)
        print(json.dumps(res, indent=2))
        return 0

    if ns.queue_cmd == "queue-cited":
        issues = fetch_github_issues(root, state="all", limit=10000, issues_json=ns.issues_json)
        res = queue_cited_pmids(
            pmids=ns.pmids,
            repo_root=root,
            cfg=cfg,
            source_issue=ns.source_issue,
            max_new=ns.max_new,
            oa_only=ns.oa_only,
            require_in_scope=ns.scope_check,
            dry_run=ns.dry_run,
            issues=issues,
            fetch=not ns.no_fetch,
        )
        print(json.dumps(res, indent=2))
        return 0

    if ns.queue_cmd == "record-processed":
        target = ns.processed_file or (root / "literature" / "processed.md")
        res = record_processed(
            processed_path=target,
            paper=ns.paper,
            pmid=ns.pmid,
            claim_count=ns.claim_count,
            claim_ids=ns.claim_ids,
            processed_date=ns.processed_date,
        )
        print(json.dumps(res, indent=2))
        return 0

    if ns.queue_cmd == "push-worktree":
        record_meta: dict[str, Any] | None = None
        if ns.record_paper or ns.record_pmid:
            if not (ns.record_paper and ns.record_pmid):
                print("ERROR: --record-paper and --record-pmid must be provided together", file=sys.stderr)
                return 2
            record_meta = {
                "paper": ns.record_paper,
                "pmid": ns.record_pmid,
                "claim_count": ns.record_claim_count,
                "claim_ids": ns.record_claim_ids,
                "processed_date": ns.record_date,
            }
        res = push_worktree(
            worktree=ns.worktree,
            slug=cfg.project.slug,
            remote=ns.remote,
            target_branch=ns.target_branch,
            max_retries=ns.max_retries,
            remove=ns.remove,
            record_meta=record_meta,
        )
        print(json.dumps(res, indent=2))
        return 0

    if ns.queue_cmd == "log-run":
        record = json.loads(ns.record_file.read_text(encoding="utf-8"))
        if ns.commit_push:
            res = log_run_and_push(root, cfg, record)
        else:
            target = ns.log_file or (root / DEFAULT_RUN_LOG_REL)
            res = append_run_log(target, record)
        print(json.dumps(res, indent=2))
        return 0

    return 2


def _cmd_build_graph(ns: argparse.Namespace) -> int:
    root = _resolve_root(ns.repo_root)
    cfg = load_config(root)
    configured = cfg.project.graph_backends
    if ns.backend == "all":
        backends = configured
    elif ns.backend:
        if ns.backend not in configured:
            print(f"ERROR: khepri.yaml graph_backend is {cfg.project.graph_backend!r}; --backend {ns.backend} "
                  "is not configured", file=sys.stderr)
            return 2
        backends = [ns.backend]
    else:
        backends = [cfg.project.default_build_backend]
    if "neo4j" not in backends and (ns.schema or ns.schema_only):
        print("ERROR: --schema/--schema-only apply only to the neo4j backend (add --backend neo4j)", file=sys.stderr)
        return 2
    rc = 0
    for backend in backends:
        if len(backends) > 1:
            print(f"== {backend} ==", flush=True)
        if backend == "ladybug":
            from khepri.core.ladybug_builder import run_build_ladybug

            code = run_build_ladybug(
                root, slug=cfg.project.slug, output=ns.output, apply=ns.apply, check=ns.check, fts=ns.fts,
            )
        else:
            code = run_build_graph(
                root,
                apply=ns.apply,
                schema=ns.schema,
                check=ns.check,
                schema_only=ns.schema_only,
                user=cfg.project.neo4j_user,
                close_issues=not ns.no_close_issues,
                cfg=cfg,
            )
        rc = rc or code
    return rc


def _cmd_verify_paper(ns: argparse.Namespace) -> int:
    cfg = _try_config(ns.repo_root)
    kw = {"tool": cfg.project.slug, "email": cfg.project.pi_email} if cfg else {}
    if ns.pmid:
        results = [verify_pmid(ns.pmid, **kw)]
    elif ns.doi:
        results = search_pmid(f"{ns.doi}[doi]", max_results=1, **kw)
    elif ns.search:
        results = search_pmid(ns.search, max_results=ns.max_results, **kw)
    else:
        print("ERROR: give a PMID, --doi or --search", file=sys.stderr)
        return 2
    print(json.dumps(results, indent=2))
    return 0 if results and not any("error" in r for r in results) else 1


def _cmd_lookup_ids(ns: argparse.Namespace) -> int:
    from khepri.core import identifiers

    argv = ([ns.field, ns.identifier] if ns.field else []) + (["--claim", str(ns.claim)] if ns.claim else [])
    root = None
    try:
        root = _resolve_root(ns.repo_root)
    except FileNotFoundError:
        pass
    return identifiers.main(argv, repo_root=root)


def _cmd_normalize_variant(ns: argparse.Namespace) -> int:
    from khepri.core import variants

    argv: list[str] = []
    for flag, val in (("--text", ns.text), ("--reference", ns.reference), ("--claim", ns.claim), ("--gene", ns.gene)):
        if val:
            argv += [flag, str(val)]
    return variants.main(argv)


def _cmd_close_graphed_issues(ns: argparse.Namespace) -> int:
    from khepri.core.issues import close_graphed_issues

    root = _resolve_root(ns.repo_root)
    res = close_graphed_issues(
        root,
        load_config(root),
        apply=ns.apply,
        limit=ns.limit,
        max_close=ns.max_close,
        delay=ns.delay,
    )
    print(json.dumps(res, indent=2))
    return 1 if (res["errors"] or res["rate_limited"]) else 0


def _passthrough(module: str):
    """Hand the remaining argv to a core module's own ``main`` (it owns its argparse)."""

    def run(ns: argparse.Namespace) -> int:
        import importlib

        return int(importlib.import_module(module).main(ns.args))

    return run


def _try_config(raw: Path | None) -> KhepriConfig | None:
    try:
        return load_config(_resolve_root(raw))
    except (FileNotFoundError, ValueError):
        return None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="khepri",
        description="Khepri-KB: disease-agnostic agentic biomedical knowledge graph harness.",
    )
    parser.add_argument("--version", action="version", version=f"khepri-kb {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    # init
    p_init = sub.add_parser("init", help="Scaffold a new disease knowledge base repo (or refresh harness files).")
    p_init.add_argument("target_dir", type=Path, help="Destination directory for the disease repository.")
    p_init.add_argument("--config", type=Path, help="Path to an existing khepri.yaml configuration file.")
    p_init.add_argument("--refresh", action="store_true", help="Upgrade an existing repo: rewrite khepri-owned files (harness, workflows, validator, scripts, schema, site assets), migrate old layouts, never touch claims or PI-owned files.")
    p_init.add_argument("--propose", action="store_true", help="with --refresh: write current templates of drifting PI-owned files to .khepri/proposed/")
    p_init.add_argument("--dry-run", action="store_true", help="with --refresh: print the plan (create/update/keep/remove, warnings) and write nothing")
    p_init.add_argument("--force", action="store_true", help="with --refresh: replace locally edited khepri-owned files (backed up to .khepri/backup/) and allow downgrades")
    p_init.add_argument("--verbose", action="store_true", help="with --refresh: list every file, including unchanged ones")
    p_init.add_argument("--no-input", action="store_true", help="with --refresh: never prompt (default when not in a terminal): edited khepri-owned files block, edited PI-owned files are kept")
    p_init.add_argument("--no-doctor", action="store_true", help="with --refresh: skip the `khepri doctor` run afterwards")
    p_init.add_argument("--slug", help="Repository slug, e.g. tsc-kb.")
    p_init.add_argument("--disease", help="Full disease name, e.g. 'Tuberous Sclerosis Complex'.")
    p_init.add_argument("--short-name", help="Short disease label, e.g. TSC.")
    p_init.add_argument("--repo", help="GitHub owner/repo slug, e.g. org/tsc-kb.")
    p_init.add_argument("--pi-name", help="Human PI full name.")
    p_init.add_argument("--pi-email", help="Human PI email for Co-authored-by trailer.")
    p_init.add_argument("--pi-github", help="Human PI GitHub handle (without @).")
    p_init.add_argument("--mondo", help="Disease MONDO CURIE.")
    p_init.add_argument("--omim", help="Disease OMIM CURIE.")
    p_init.add_argument("--summary", help="Optional lead summary paragraph for README.")
    p_init.add_argument("--genes", nargs="*", help="Core gene symbols.")
    p_init.add_argument("--seed-pmids", nargs="*", help="Initial seed PubMed IDs.")
    p_init.add_argument("--khepri-spec", help="Optional PEP 508 khepri-kb dependency spec for pyproject.toml.")
    p_init.add_argument("--graph-backend", choices=["ladybug", "neo4j", "both"], default="ladybug", help="Graph database backend(s) (default: ladybug).")
    p_init.set_defaults(func=_cmd_init)

    # github-setup
    p_gh = sub.add_parser("github-setup", help="Create standard GitHub issue labels for this repository.")
    p_gh.add_argument("--repo-root", type=Path, default=None)
    p_gh.add_argument("--dry-run", action="store_true")
    p_gh.set_defaults(func=_cmd_github_setup)

    # seed
    p_seed = sub.add_parser("seed", help="Verify, deduplicate, and open paper-reading issues for seed PMIDs.")
    p_seed.add_argument("--repo-root", type=Path, default=None)
    p_seed.add_argument("--pmids", nargs="*", help="PMIDs to seed (defaults to disease.seed_pmids in khepri.yaml).")
    p_seed.add_argument("--max-new", type=int, default=25)
    p_seed.add_argument("--oa-only", action="store_true")
    p_seed.add_argument("--scope-check", action="store_true", help="skip papers classified as flagged_drift by disease.scope_drift")
    p_seed.add_argument("--dry-run", action="store_true")
    p_seed.add_argument("--offline", action="store_true")
    p_seed.add_argument("--no-fetch", action="store_true")
    p_seed.add_argument("--issues-json", type=Path, default=None)
    p_seed.set_defaults(func=_cmd_seed)

    # doctor
    p_doc = sub.add_parser("doctor", help="Audit repository configuration, governance, hooks, and validator health.")
    p_doc.add_argument("--repo-root", type=Path, default=None)
    p_doc.set_defaults(func=_cmd_doctor)

    # validate
    p_val = sub.add_parser("validate", help="Run claim validator and folder invariants.")
    p_val.add_argument("--repo-root", type=Path, default=None)
    p_val.add_argument("--file", "--files", dest="files", nargs="*", type=Path, default=None,
                       help="validate only these claim files (folder invariants still cover every folder)")
    p_val.set_defaults(func=_cmd_validate)

    # stats
    p_stats = sub.add_parser("stats", help="Refresh README.md KPI stats block (claims, unique triples, papers).")
    p_stats.add_argument("--repo-root", type=Path, default=None)
    p_stats.add_argument("--dry-run", action="store_true")
    p_stats.add_argument("--no-fetch", action="store_true", help="skip the NCBI PubMed count (use the cache)")
    p_stats.set_defaults(func=_cmd_stats)

    # plots
    p_plots = sub.add_parser("plots", help="Regenerate literature CDF, field breakdown, and OA stacked figures.")
    p_plots.add_argument("--repo-root", type=Path, default=None)
    p_plots.add_argument("--no-fetch", action="store_true")
    p_plots.add_argument("--no-graph", action="store_true", help="skip the graph overview figures")
    p_plots.add_argument("--no-scope-drift", action="store_true", help="skip the scope-drift figure")
    p_plots.add_argument("--only", choices=["all", "literature", "graph", "scope-drift"], default="all",
                         help="run only one plot subset (enables parallel execution in CI)")
    p_plots.add_argument("--git-ref", default=None, help="scope drift: read claims/accepted from this git ref")
    p_plots.set_defaults(func=_cmd_plots)

    # pages
    p_pages = sub.add_parser("pages", help="Build static GitHub Pages site from README.md.")
    p_pages.add_argument("--repo-root", type=Path, default=None)
    p_pages.add_argument("--output", type=Path, default=None)
    p_pages.add_argument("--hairball-gif", type=Path, default=None, help="use this rotating graph GIF on the site")
    p_pages.add_argument("--hairball-3d", action="store_true", help="render the rotating 3D graph GIF (docs extra)")
    p_pages.set_defaults(func=_cmd_pages)

    # ids
    p_ids = sub.add_parser(
        "ids",
        help="pending: new hex ID; accept/reject <pending_id>: assign C####/R#### and move the file; resurrect <R####>.",
    )
    p_ids.add_argument("id_action", choices=["pending", "accept", "reject", "resurrect"])
    p_ids.add_argument("target", nargs="?", help="pending_id (accept/reject) or R#### (resurrect)")
    p_ids.add_argument("--by", default="curator", help="agent handle (or 'human') recorded in curation_history")
    p_ids.add_argument("--date", help="event date YYYY-MM-DD (default: today)")
    p_ids.add_argument("--class", dest="rejection_class", choices=["structural", "biological"])
    p_ids.add_argument("--reason")
    p_ids.add_argument("--repo-root", type=Path, default=None)
    p_ids.set_defaults(func=_cmd_ids)

    # queue
    p_q = sub.add_parser("queue", help="Deterministic queue, dedup, and serialized worktree-push commands.")
    p_q.add_argument("--repo-root", type=Path, default=None)
    qsub = p_q.add_subparsers(dest="queue_cmd", required=True)

    ql = qsub.add_parser("list-ready")
    ql.add_argument("--limit", type=int, default=20)
    ql.add_argument("--include-non-oa", action="store_true")
    ql.add_argument("--primary-only", action="store_true")
    ql.add_argument("--issues", type=int, nargs="*")
    ql.add_argument("--issues-json", type=Path)
    ql.add_argument("--no-fetch", action="store_true")

    qd = qsub.add_parser("dedup-check")
    qd.add_argument("--pmids", nargs="+", required=True)
    qd.add_argument("--offline", action="store_true")
    qd.add_argument("--issues-json", type=Path)
    qd.add_argument("--no-fetch", action="store_true")

    qq = qsub.add_parser("queue-cited")
    qq.add_argument("--pmids", nargs="+", required=True)
    qq.add_argument("--source-issue", type=int)
    qq.add_argument("--max-new", type=int, default=25)
    qq.add_argument("--oa-only", action="store_true")
    qq.add_argument("--scope-check", action="store_true", help="skip papers classified as flagged_drift by disease.scope_drift")
    qq.add_argument("--dry-run", action="store_true")
    qq.add_argument("--issues-json", type=Path)
    qq.add_argument("--no-fetch", action="store_true")

    qx = qsub.add_parser("rescue-paywalled", help="Find open-access copies (Europe PMC, Unpaywall PDF) for paywalled paper issues; dry run unless --apply.")
    qx.add_argument("--limit", type=int, default=100)
    qx.add_argument("--dry-run", action="store_true")
    qx.add_argument("--apply", action="store_true")
    qx.add_argument("--pace-seconds", type=float, default=1.5)
    qx.add_argument("--issues-json", type=Path, default=None)
    qx.add_argument("--no-fetch", action="store_true")
    qr = qsub.add_parser("record-processed")
    qr.add_argument("--processed-file", type=Path)
    qr.add_argument("--paper", required=True)
    qr.add_argument("--pmid", required=True)
    qr.add_argument("--claim-count", type=int, required=True)
    qr.add_argument("--claim-ids", nargs="*", default=[])
    qr.add_argument("--date", dest="processed_date")

    qp = qsub.add_parser("push-worktree")
    qp.add_argument("--worktree", type=Path, required=True)
    qp.add_argument("--remote", default="origin")
    qp.add_argument("--target-branch", default="main")
    qp.add_argument("--max-retries", type=int, default=5)
    qp.add_argument("--remove", action="store_true")
    qp.add_argument("--record-paper")
    qp.add_argument("--record-pmid")
    qp.add_argument("--record-claim-count", type=int, default=0)
    qp.add_argument("--record-claim-ids", nargs="*", default=[])
    qp.add_argument("--record-date")

    qg = qsub.add_parser("log-run")
    qg.add_argument("--record-file", type=Path, required=True)
    qg.add_argument("--log-file", type=Path)
    qg.add_argument("--commit-push", action="store_true")
    p_q.set_defaults(func=_cmd_queue)

    # build-graph
    p_bg = sub.add_parser("build-graph", help="Deterministically build or check the graph (backend from khepri.yaml: neo4j, ladybug or both).")
    p_bg.add_argument("--repo-root", type=Path, default=None)
    p_bg.add_argument("--apply", action="store_true")
    p_bg.add_argument("--schema", action="store_true")
    p_bg.add_argument("--check", action="store_true")
    p_bg.add_argument("--schema-only", action="store_true")
    p_bg.add_argument("--no-close-issues", action="store_true", help="with live --apply: do not close graphed paper issues")
    p_bg.add_argument("--output", type=Path, default=None, help="ladybug backend: .lbug path (default knowledge-graph/<slug>.lbug)")
    p_bg.add_argument("--fts", action="store_true", help="ladybug backend: build the BM25 full-text index over claim text")
    p_bg.add_argument("--backend", choices=["ladybug", "neo4j", "all"],
                      help="default: ladybug when configured, else neo4j; 'all' builds every configured backend")
    p_bg.set_defaults(func=_cmd_build_graph)

    # verify-paper
    p_vp = sub.add_parser("verify-paper", help="Verify a PMID/DOI against PubMed before queueing or extracting it.")
    p_vp.add_argument("pmid", nargs="?")
    p_vp.add_argument("--doi")
    p_vp.add_argument("--search", help="free-text PubMed query")
    p_vp.add_argument("--max-results", type=int, default=5)
    p_vp.add_argument("--repo-root", type=Path, default=None)
    p_vp.set_defaults(func=_cmd_verify_paper)

    # lookup-ids
    p_li = sub.add_parser("lookup-ids", help="Resolve a claim's identifiers (taxon, cell line/type, tissue, assay, allele, ECO) and print each label.")
    p_li.add_argument("field", nargs="?")
    p_li.add_argument("identifier", nargs="?")
    p_li.add_argument("--claim", type=Path)
    p_li.add_argument("--repo-root", type=Path, default=None)
    p_li.set_defaults(func=_cmd_lookup_ids)

    # normalize-variant
    p_nv = sub.add_parser("normalize-variant", help="Normalize an HGVS variant to GRCh38 + MANE Select via VariantValidator.")
    p_nv.add_argument("--text")
    p_nv.add_argument("--reference")
    p_nv.add_argument("--claim", type=Path)
    p_nv.add_argument("--gene")
    p_nv.set_defaults(func=_cmd_normalize_variant)

    # fetch / clean-text (arguments are parsed by the core modules themselves)
    p_fe = sub.add_parser("fetch", help="Fetch a paper by PMID or DOI (metadata JSON; full text via PMC, Europe PMC, Unpaywall, local PDF).", add_help=False)
    p_fe.add_argument("args", nargs=argparse.REMAINDER)
    p_fe.set_defaults(func=_passthrough(_PASSTHROUGH["fetch"]))
    p_ct = sub.add_parser("clean-text", help="Convert a PDF or PMC article to markdown (marker-pdf; `uv sync --extra ocr`).", add_help=False)
    p_ct.add_argument("args", nargs=argparse.REMAINDER)
    p_ct.set_defaults(func=_passthrough(_PASSTHROUGH["clean-text"]))
    p_en = sub.add_parser("refresh-entity-names", help="Backfill missing names in knowledge-graph/seeds/entity_names.csv (SRI, Cellosaurus, UniProt, OLS; dry run by default).", add_help=False)
    p_en.add_argument("args", nargs=argparse.REMAINDER)
    p_en.set_defaults(func=_passthrough(_PASSTHROUGH["refresh-entity-names"]))
    p_ev = sub.add_parser("eval-harness", help="A/B behavioural eval of harness text between two git refs (runtime-agnostic; --list to preview).", add_help=False)
    p_ev.add_argument("args", nargs=argparse.REMAINDER)
    p_ev.set_defaults(func=_passthrough(_PASSTHROUGH["eval-harness"]))
    p_ai = sub.add_parser("assertion-ids", help="Assign Assertion IDs and lifecycle transitions (accept/reject/return).", add_help=False)
    p_ai.add_argument("args", nargs=argparse.REMAINDER)
    p_ai.set_defaults(func=_passthrough(_PASSTHROUGH["assertion-ids"]))
    p_sr = sub.add_parser("search", help="Deterministic fused RRF, entity, path, text, and cluster search over accepted claims.", add_help=False)
    p_sr.add_argument("args", nargs=argparse.REMAINDER)
    p_sr.set_defaults(func=_passthrough(_PASSTHROUGH["search"]))
    p_ep = sub.add_parser("evidence-packet", help="Emit selected accepted claims and same-publication context at a Git revision.", add_help=False)
    p_ep.add_argument("args", nargs=argparse.REMAINDER)
    p_ep.set_defaults(func=_passthrough(_PASSTHROUGH["evidence-packet"]))
    p_sa = sub.add_parser("similar-assertions", help="Nominate candidate duplicate Assertion pairs by wording and shared claims.", add_help=False)
    p_sa.add_argument("args", nargs=argparse.REMAINDER)
    p_sa.set_defaults(func=_passthrough(_PASSTHROUGH["similar-assertions"]))
    p_mc = sub.add_parser("mcp", help="Run the read-only LadybugDB Model Context Protocol (MCP) oracle server (`uv sync --extra mcp`).", add_help=False)
    p_mc.add_argument("args", nargs=argparse.REMAINDER)
    p_mc.set_defaults(func=_passthrough(_PASSTHROUGH["mcp"]))
    p_qq = sub.add_parser("questions", help="Manage the git-native scientific question backlog (validate, score-readiness, record-mined, ingest).", add_help=False)
    p_qq.add_argument("args", nargs=argparse.REMAINDER)
    p_qq.set_defaults(func=_passthrough(_PASSTHROUGH["questions"]))
    p_rb = sub.add_parser("check-review-batch", help="Verify curator disposition coverage against an expected list of pending claim IDs.", add_help=False)
    p_rb.add_argument("args", nargs=argparse.REMAINDER)
    p_rb.set_defaults(func=_passthrough(_PASSTHROUGH["check-review-batch"]))
    p_bg2 = sub.add_parser("batch-ground", help="Batch ontology CURIE resolution via SRI Name Resolver, Node Normalizer, and OLS4.", add_help=False)
    p_bg2.add_argument("args", nargs=argparse.REMAINDER)
    p_bg2.set_defaults(func=_passthrough(_PASSTHROUGH["batch-ground"]))
    p_au = sub.add_parser("sync-authors", help="Sync OpenAlex author & institution credit tables for processed papers.", add_help=False)
    p_au.add_argument("args", nargs=argparse.REMAINDER)
    p_au.set_defaults(func=_passthrough(_PASSTHROUGH["sync-authors"]))
    p_st = sub.add_parser("check-staleness", help="Detect accepted Assertions with new matching claims since their corpus_commit.", add_help=False)
    p_st.add_argument("args", nargs=argparse.REMAINDER)
    p_st.set_defaults(func=_passthrough(_PASSTHROUGH["check-staleness"]))

    # close-graphed-issues
    p_cg = sub.add_parser("close-graphed-issues", help="Close paper issues whose claims are all accepted and in the graph (dry run by default).")
    p_cg.add_argument("--apply", action="store_true")
    p_cg.add_argument("--limit", type=int, default=10000, help="Max open GitHub issues to scan (default: 10000)")
    p_cg.add_argument("--max-close", type=int, default=0, help="Max eligible issues to close in one run (0 = unlimited)")
    p_cg.add_argument("--delay", type=float, default=0.0, help="Seconds to sleep between issue closures (default: 0.0)")
    p_cg.add_argument("--repo-root", type=Path, default=None)
    p_cg.set_defaults(func=_cmd_close_graphed_issues)

    return parser


_PASSTHROUGH = {
    "fetch": "khepri.core.fetcher",
    "clean-text": "khepri.core.text_cleaner",
    "refresh-entity-names": "khepri.core.entity_names",
    "eval-harness": "khepri.core.eval_harness",
    "assertion-ids": "khepri.core.assertion_ids",
    "search": "khepri.core.search",
    "evidence-packet": "khepri.core.evidence_packet",
    "similar-assertions": "khepri.core.similar_assertions",
    "mcp": "khepri.core.mcp_oracle",
    "questions": "khepri.core.questions",
    "check-review-batch": "khepri.core.review_batch",
    "batch-ground": "khepri.core.batch_ground",
    "sync-authors": "khepri.core.authors",
    "check-staleness": "khepri.core.assertion_staleness",
}


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] in _PASSTHROUGH:
        import importlib

        return int(importlib.import_module(_PASSTHROUGH[args[0]]).main(args[1:]))
    parser = build_parser()
    ns = parser.parse_args(args)
    return int(ns.func(ns))


if __name__ == "__main__":
    raise SystemExit(main())
