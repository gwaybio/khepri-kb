"""Harness template rendering, refresh migration, and claims/secondary/ support."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from khepri.cli import main as khepri_main
from khepri.config import load_config
from khepri.core.validator import check_claim_folders
from khepri.templates.harness import HARNESS_DIR, SKILL_BASES, placeholders, render

ROLES = list(SKILL_BASES)


def _init(target: Path) -> None:
    rc = khepri_main(
        [
            "init", str(target),
            "--slug", "tsc-kb", "--disease", "Tuberous Sclerosis Complex", "--short-name", "TSC",
            "--repo", "example-org/tsc-kb", "--pi-name", "Jane Doe", "--pi-email", "jane@example.org",
            "--pi-github", "janedoe",
        ]
    )
    assert rc == 0


def test_every_role_has_soul_and_skill_templates() -> None:
    for role in ROLES:
        assert (HARNESS_DIR / "souls" / f"{role}.md").is_file(), role
        assert (HARNESS_DIR / "role_skills" / role / "SKILL.md").is_file(), role


def test_unknown_placeholder_is_an_error(tmp_path: Path) -> None:
    _init(tmp_path / "r")
    cfg = load_config(tmp_path / "r")
    assert render("{{extractor.name}} / {{skill.curator}}", cfg) == "Extractor / tsc-kb-curate-claims"
    with pytest.raises(KeyError):
        render("{{extractr.name}}", cfg)
    assert "graph_builder.handle" in placeholders(cfg)


def test_scaffold_lays_out_role_skills_and_passes_its_own_harness_tests(tmp_path: Path) -> None:
    repo = tmp_path / "tsc-kb"
    _init(repo)
    skills = repo / ".hermes" / "agentic_harness" / "skills"
    assert (skills / "README.md").is_file()
    assert (skills / "role_skills" / "extractor" / "tsc-kb-extract-claims" / "SKILL.md").is_file()
    assert (skills / "role_skills" / "graph-builder" / "tsc-kb-graph-migrations" / "SKILL.md").is_file()
    assert (skills / "agent_skills" / "orchestrator" / "tsc-kb-harness-changes" / "SKILL.md").is_file()
    assert (skills / "agent_skills" / "extractor" / ".gitkeep").is_file()
    assert (repo / "claims" / "secondary" / ".gitkeep").is_file()
    assert (repo / "knowledge-graph" / "schema" / "constraints.cypher").is_file()
    assert (repo / "logs" / ".gitkeep").is_file()
    assert not (repo / "knowledge_graph").exists() and not (repo / "swarm_memory").exists()
    entries = json.loads((repo / ".agents" / "skills.json").read_text())["entries"]
    assert {"path": ".hermes/agentic_harness/skills/agent_skills/curator"} in entries

    res = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(repo / "tests")],
        capture_output=True, text=True, cwd=repo,
    )
    assert res.returncode == 0, res.stdout + res.stderr


def test_refresh_migrates_legacy_layout_and_keeps_agent_skills(tmp_path: Path) -> None:
    repo = tmp_path / "tsc-kb"
    _init(repo)
    # Simulate a repository scaffolded by an older khepri-kb.
    (repo / "knowledge-graph").rename(repo / "knowledge_graph")
    (repo / "logs" / ".gitkeep").unlink()
    (repo / "logs").rmdir()
    (repo / "swarm_memory").mkdir()
    (repo / "swarm_memory" / "claim_pipeline_runs_log.jsonl").write_text('{"run": 1}\n')
    shutil.rmtree(repo / "claims" / "secondary")
    learned = repo / ".hermes" / "agentic_harness" / "skills" / "agent_skills" / "curator" / "my-lesson" / "SKILL.md"
    learned.parent.mkdir(parents=True)
    learned.write_text("---\nname: my-lesson\ndescription: kept\n---\n")
    hermes_cfg = repo / ".hermes" / "profiles" / "curator" / "config.yaml"
    hermes_cfg.write_text("model: {}\n")

    assert khepri_main(["init", str(repo), "--refresh"]) == 0

    assert (repo / "knowledge-graph" / "schema" / "indexes.cypher").is_file()
    assert not (repo / "knowledge_graph").exists()
    assert (repo / "logs" / "claim_pipeline_runs_log.jsonl").read_text() == '{"run": 1}\n'
    assert not (repo / "swarm_memory").exists()
    assert (repo / "claims" / "secondary" / ".gitkeep").is_file()
    assert learned.is_file()
    assert hermes_cfg.is_file()


def _pending_claim(pid: str, tier: str) -> dict:
    return {
        "pending_id": pid, "claim_id": None, "status": "pending", "source_tier": tier,
        "curation_history": [{"event": "extracted", "date": "2026-01-01", "agent": "extractor"}],
    }


def test_folder_invariants_for_secondary_claims(tmp_path: Path) -> None:
    repo = tmp_path / "tsc-kb"
    _init(repo)
    sec = repo / "claims" / "secondary"
    (sec / "pending_0000abcd.json").write_text(json.dumps(_pending_claim("0000abcd", "secondary")))
    ok, errors, counts = check_claim_folders(repo)
    assert ok, errors
    assert counts["secondary"] == 1

    (repo / "claims" / "pending" / "pending_0000beef.json").write_text(json.dumps(_pending_claim("0000beef", "secondary")))
    ok, errors, _ = check_claim_folders(repo)
    assert not ok and any("belong in claims/secondary/" in e for e in errors)

    # Older repos without claims/secondary/ still validate.
    (repo / "claims" / "pending" / "pending_0000beef.json").unlink()
    shutil.rmtree(sec)
    ok, errors, _ = check_claim_folders(repo)
    assert ok, errors
