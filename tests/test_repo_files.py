"""GitHub automation renderers: workflows, issue templates, dependabot, pre-commit, PR-Agent.

Offline only. The CI path classifier and changed-claims validation steps are executed in a
throwaway git repository with a stub `uv` on PATH, so the path-aware gating is tested for real.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest
import yaml

from khepri.config import DiseaseConfig, KhepriConfig, ProjectConfig
from khepri.templates import repo_files as rf

FORBIDDEN = re.compile(
    r"\b(nf1|nf-1|neurofibromin|neurofibromatosis|selumetinib|mirdametinib|gregory|graude|dirk|otto|"
    r"archie|rey|kim|stan|emily|milo|nf1-swarm|discord)\b",
    re.IGNORECASE,
)


def _cfg(backend: str = "neo4j", include_verifier: bool = True) -> KhepriConfig:
    return KhepriConfig(
        project=ProjectConfig(
            slug="tsc-kb",
            github_repo="example-org/tsc-kb",
            pi_name="Jane Doe",
            pi_email="jane@example.org",
            pi_github="janedoe",
            graph_backend=backend,
            include_verifier=include_verifier,
        ),
        disease=DiseaseConfig(name="Tuberous Sclerosis Complex", short_name="TSC"),
    )


def _wf(text: str) -> dict:
    data = yaml.safe_load(text)
    data["on"] = data.pop(True, data.get("on"))  # PyYAML parses the bare `on:` key as True
    return data


def _step(job: dict, name_prefix: str) -> dict:
    return next(s for s in job["steps"] if s.get("name", "").startswith(name_prefix))


# --------------------------------------------------------------------------- all files


@pytest.mark.parametrize("backend", ["neo4j", "ladybug", "both"])
def test_every_file_parses_and_is_generic(backend: str) -> None:
    files = rf.github_automation_files(_cfg(backend))
    dests = [d for d, _ in files]
    assert len(dests) == len(set(dests))
    for dest, content in files:
        if dest.endswith(".toml"):
            tomllib.loads(content)
        else:
            assert yaml.safe_load(content), dest
        hit = FORBIDDEN.search(content)
        assert not hit, f"{dest}: {hit.group(0)!r}"
        # `.hermes/` is the harness directory (a path, not a runtime dependency); no other mention allowed
        assert "hermes" not in content.lower().replace(".hermes/", ""), dest
        assert "<<" not in content or not re.search(r"<<[a-z_]+>>", content), dest
    assert ".github/ISSUE_TEMPLATE/memory.yml" not in dests


def test_issue_template_set_and_verifier_toggle() -> None:
    names = {Path(d).name for d, _ in rf.github_automation_files(_cfg()) if "ISSUE_TEMPLATE" in d}
    assert names == {"paper_read.yml", "claim.yml", "curation.yml", "engineering.yml",
                     "graph_task.yml", "question.yml", "verification.yml"}
    without = {Path(d).name for d, _ in rf.github_automation_files(_cfg(include_verifier=False))}
    assert "verification.yml" not in without
    claim = yaml.safe_load(rf.render_issue_template_claim(_cfg(include_verifier=False)))
    status = next(b for b in claim["body"] if b["id"] == "status")
    assert not any("Verified" in o["label"] for o in status["attributes"]["options"])


def test_issue_templates_use_configured_agents() -> None:
    cfg = _cfg()
    cfg.agents["curator"].name, cfg.agents["curator"].handle, cfg.agents["curator"].tag = "Ada", "ada", "ADA"
    cur = yaml.safe_load(rf.render_issue_template_curation(cfg))
    assert cur["title"].startswith("[ADA]") and "ada" in cur["labels"]
    eng = yaml.safe_load(rf.render_issue_template_engineering(cfg))
    assert cfg.agent("infra_engineer").handle in eng["labels"]
    gt = yaml.safe_load(rf.render_issue_template_graph_task(cfg))
    assert cfg.agent("graph_builder").tag in gt["title"]
    claim = yaml.safe_load(rf.render_issue_template_claim(cfg))
    types = next(b for b in claim["body"] if b["id"] == "claim_type")["attributes"]["options"]
    assert "molecular_function" in types
    for text in (rf.render_issue_template_curation(cfg), rf.render_issue_template_graph_task(cfg)):
        assert "@" not in text  # no at-mentions in generated templates


# --------------------------------------------------------------------------- workflows


def test_ci_jobs_follow_graph_backends() -> None:
    neo = _wf(rf.render_workflow_ci(_cfg("neo4j")))
    assert set(neo["jobs"]) == {"changes", "validate", "graph-health"}
    assert "ladybug" not in rf.render_workflow_ci(_cfg("neo4j"))
    lb = _wf(rf.render_workflow_ci(_cfg("ladybug")))
    assert set(lb["jobs"]) == {"changes", "validate"}
    assert any("LadybugDB" in s.get("name", "") for s in lb["jobs"]["validate"]["steps"])
    both = rf.render_workflow_ci(_cfg("both"))
    assert "graph-health" in _wf(both)["jobs"] and "--backend ladybug" in both
    assert "pull_request" in neo["on"] and "workflow_dispatch" in neo["on"]
    tests = _step(neo["jobs"]["validate"], "Harness and validator tests")
    assert tests["run"] == "uv run pytest -q" and "code_or_specs" in tests["if"]
    gh = neo["jobs"]["graph-health"]
    assert "KHEPRI_BUILD_LIVE" in str(gh) and "secrets.NEO4J_PASSWORD" in str(gh)


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    if not shutil.which("git") or not shutil.which("bash"):
        pytest.skip("git and bash required")
    r = tmp_path / "repo"
    r.mkdir()
    _git(r, "init", "-q", "-b", "main")
    _git(r, "config", "user.email", "t@example.org")
    _git(r, "config", "user.name", "t")
    for rel in ("claims/pending/pending_aaaaaaaa.json", "claims/accepted/C0001.json", "tests/test_x.py"):
        (r / rel).parent.mkdir(parents=True, exist_ok=True)
        (r / rel).write_text("{}\n")
    _git(r, "add", "-A")
    _git(r, "commit", "-qm", "base")
    return r


def _commit(r: Path, *rels: str) -> None:
    for rel in rels:
        (r / rel).parent.mkdir(parents=True, exist_ok=True)
        (r / rel).write_text('{"changed": true}\n')
    _git(r, "add", "-A")
    _git(r, "commit", "-qm", "change")


def _run_step(r: Path, script: str, env: dict[str, str]) -> tuple[dict[str, str], str]:
    out = r.parent / "gh_output"
    out.write_text("")
    log = r.parent / "uv_calls"
    log.write_text("")
    bindir = r.parent / "bin"
    bindir.mkdir(exist_ok=True)
    stub = bindir / "uv"
    stub.write_text(f'#!/usr/bin/env bash\necho "$*" >> "{log}"\n')
    stub.chmod(0o755)
    full_env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "GITHUB_OUTPUT": str(out), **env}
    subprocess.run(["bash", "-eo", "pipefail", "-c", script], cwd=r, env=full_env, check=True,
                   capture_output=True, text=True)
    flags = dict(line.split("=", 1) for line in out.read_text().splitlines() if "=" in line)
    return flags, log.read_text()


def _ci_steps() -> tuple[str, str]:
    wf = _wf(rf.render_workflow_ci(_cfg()))
    classify = _step(wf["jobs"]["changes"], "Classify changed paths")["run"]
    validate = _step(wf["jobs"]["validate"], "Validate claims")["run"]
    return classify, validate


def test_claim_only_push_validates_only_changed_claims(repo: Path) -> None:
    classify, validate = _ci_steps()
    before = _git(repo, "rev-parse", "HEAD")
    _commit(repo, "claims/pending/pending_bbbbbbbb.json", "claims/accepted/C0001.json")
    env = {"EVENT_NAME": "push", "BEFORE": before, "AFTER": _git(repo, "rev-parse", "HEAD")}
    flags, _ = _run_step(repo, classify, env)
    assert flags == {"claims_any": "true", "claims_accepted": "true", "code_or_specs": "false",
                     "graph_or_seeds": "false"}
    _, calls = _run_step(repo, validate, {**env, "CODE_OR_SPECS": flags["code_or_specs"]})
    assert calls.split() == ["run", "khepri", "validate", "--files",
                             "claims/accepted/C0001.json", "claims/pending/pending_bbbbbbbb.json"]


def test_code_change_runs_full_validation(repo: Path) -> None:
    classify, validate = _ci_steps()
    before = _git(repo, "rev-parse", "HEAD")
    _commit(repo, "tests/test_x.py", "claims/pending/pending_cccccccc.json")
    env = {"EVENT_NAME": "pull_request", "BEFORE": before, "AFTER": _git(repo, "rev-parse", "HEAD")}
    flags, _ = _run_step(repo, classify, env)
    assert flags["code_or_specs"] == "true" and flags["claims_accepted"] == "false"
    _, calls = _run_step(repo, validate, {**env, "CODE_OR_SPECS": "true"})
    assert calls.strip() == "run khepri validate"


def test_graph_change_and_unknown_base(repo: Path) -> None:
    classify, _ = _ci_steps()
    before = _git(repo, "rev-parse", "HEAD")
    _commit(repo, "knowledge-graph/seeds/entity_names.csv")
    after = _git(repo, "rev-parse", "HEAD")
    flags, _ = _run_step(repo, classify, {"EVENT_NAME": "push", "BEFORE": before, "AFTER": after})
    assert flags == {"claims_any": "false", "claims_accepted": "false", "code_or_specs": "false",
                     "graph_or_seeds": "true"}
    flags, _ = _run_step(repo, classify, {"EVENT_NAME": "push", "BEFORE": "0" * 40, "AFTER": after})
    assert set(flags.values()) == {"true"}  # new branch / force push: run everything


def test_update_stats_concurrency_retry_loop_and_commands() -> None:
    cfg = _cfg()
    text = rf.render_workflow_update_stats(cfg)
    wf = _wf(text)
    assert wf["name"] == rf.UPDATE_STATS_WORKFLOW_NAME
    assert wf["concurrency"] == {"group": "update-stats", "cancel-in-progress": False}
    job = wf["jobs"]["update-stats"]
    assert job["permissions"]["contents"] == "write"
    par = _step(job, "Generate plots and refresh entity names in parallel")["run"]
    for needle in ("uv run --no-sync khepri refresh-entity-names --apply --csv /tmp/stats_stage/entity_names.csv",
                   "uv run --no-sync khepri plots --only literature",
                   "uv run --no-sync khepri plots --only graph",
                   "uv run --no-sync khepri plots --only scope-drift"):
        assert needle in par, needle
    run = _step(job, "Update stats and push with retry")["run"]
    for needle in ("git fetch origin main", "git reset --hard origin/main", "git push origin HEAD:main",
                   "uv run --no-sync khepri stats", "max_attempts=5", cfg.coauthor_trailer,
                   cfg.agent("statistician").git_email(cfg.project.bot_domain)):
        assert needle in run, needle
    for p in rf.STATS_OUTPUT_PATHS:
        assert p in run
    assert "github-actions[bot]" in rf.render_workflow_update_stats()  # cfg-less fallback


def test_pages_action_versions_and_stats_trigger() -> None:
    text = rf.render_workflow_pages(_cfg())
    for action in ("actions/configure-pages@v6", "actions/upload-pages-artifact@v5", "actions/deploy-pages@v5"):
        assert action in text
    wf = _wf(text)
    assert wf["on"]["workflow_run"]["workflows"] == [rf.UPDATE_STATS_WORKFLOW_NAME]
    assert wf["concurrency"]["cancel-in-progress"] is False
    assert "khepri pages --output _site" in text


@pytest.mark.parametrize("backend", ["neo4j", "ladybug", "both"])
def test_daily_health(backend: str) -> None:
    text = rf.render_workflow_daily_health(_cfg(backend))
    wf = _wf(text)
    assert wf["on"]["schedule"][0]["cron"] == "0 8 * * *"
    assert "uv run khepri validate" in text
    assert ("--backend neo4j --apply" in text) == (backend != "ladybug")
    assert ("--backend ladybug" in text) == (backend != "neo4j")
    cg = wf["jobs"]["close-graphed-issues"]
    assert cg["needs"] == "health"
    assert cg["permissions"]["issues"] == "write"
    assert "khepri close-graphed-issues" in text
    assert "--max-close 250 --delay 1.5" in text


def test_pr_agent_secrets_by_name_only() -> None:
    text = rf.render_workflow_pr_agent()
    wf = _wf(text)
    assert set(wf["on"]) == {"issue_comment", "pull_request"}
    for name in ("GEMINI_API_KEY", "ANTHROPIC_API_KEY"):
        assert f"secrets.{name}" in text
    assert "vars.PR_AGENT_MODEL" in text
    run_env = _step(wf["jobs"]["pr_agent"], "Run PR-Agent")["env"]
    for key, value in run_env.items():
        if "KEY" in key or "TOKEN" in key:
            assert value.startswith("${{ secrets."), key
    assert not re.search(r"(sk-ant-|AIza)[A-Za-z0-9_-]{8,}", text)
    toml = tomllib.loads(rf.render_pr_agent_toml(_cfg()))
    assert toml["github_action_config"]["auto_review"] is True
    assert "tsc-kb" in toml["pr_reviewer"]["extra_instructions"]
    assert "model" not in toml["config"]


def test_dependabot_and_pre_commit() -> None:
    dep = yaml.safe_load(rf.render_dependabot())
    assert {u["package-ecosystem"] for u in dep["updates"]} == {"pip", "github-actions"}
    pc = yaml.safe_load(rf.render_pre_commit_config())
    hooks = {h["id"]: h for r in pc["repos"] for h in r["hooks"]}
    assert hooks["validate-claims"]["entry"] == "uv run khepri validate --files"
    assert hooks["validate-claims"]["pass_filenames"] is True
    assert re.match(hooks["validate-claims"]["files"], "claims/pending/pending_1a2b3c4d.json")
    assert not re.match(hooks["validate-claims"]["files"], "claims/schema.json")
    assert "scripts/enforce_coauthor.sh" in hooks["install-commit-msg-hook"]["entry"]



def test_pr_agent_without_key_warns_and_skips() -> None:
    wf = yaml.safe_load(rf.render_workflow_pr_agent())
    job = wf["jobs"]["pr_agent"]
    sel = _step(job, "Select LLM provider from repository secrets")["run"]
    assert "exit 1" not in sel and "::warning" in sel and "khepri-kb#pr-agent-review-setup" in sel
    assert _step(job, "Run PR-Agent")["if"] == "steps.provider.outputs.enabled == 'true'"
    readme = (Path(__file__).resolve().parents[1] / "README.md").read_text()
    assert "## PR-Agent review setup" in readme
