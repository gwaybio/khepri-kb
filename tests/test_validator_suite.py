"""Scaffold a repo and run its generated claim-validator test suite (scientific-governance/claim-validation-harness)."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import yaml

from khepri.cli import main as khepri_main
from khepri.templates import STATIC_DIR

HARNESS_SRC = STATIC_DIR / "claim-validation-harness"
HARNESS_REL = Path("scientific-governance") / "claim-validation-harness"
SUITE = sorted(p.name for p in HARNESS_SRC.glob("test_*.py")) + ["harness_fixtures.py"]
FIXTURES = sorted(p.name for p in (HARNESS_SRC / "fixtures").glob("*.json"))


def _init(repo: Path) -> None:
    rc = khepri_main([
        "init", str(repo), "--slug", "brca-kb", "--disease", "Breast Cancer", "--short-name", "BC",
        "--repo", "example-org/brca-kb", "--pi-name", "Jane Doe", "--pi-email", "jane@example.org",
        "--pi-github", "janedoe", "--mondo", "MONDO:0007254", "--genes", "BRCA1", "BRCA2",
    ])
    assert rc == 0


def _ensure_suite(repo: Path) -> None:
    """The scaffold writes the whole suite, byte-identical to the package's copy."""
    dest = repo / HARNESS_REL
    for name in SUITE + [f"fixtures/{f}" for f in FIXTURES]:
        target, source = dest / name, HARNESS_SRC / name
        assert target.is_file(), f"{name} was not scaffolded"
        assert target.read_bytes() == source.read_bytes(), f"{name} differs from the khepri template"


def _run_suite(repo: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(HARNESS_REL)],
        capture_output=True, text=True, cwd=repo,
    )


def test_suite_and_fixtures_are_disease_neutral_package_files() -> None:
    assert len(SUITE) == 10 and len(FIXTURES) == 3
    for name in FIXTURES:
        claim = json.loads((HARNESS_SRC / "fixtures" / name).read_text(encoding="utf-8"))
        assert claim["status"] in ("accepted", "rejected")


def test_generated_validator_suite_passes_on_a_fresh_scaffold(tmp_path: Path) -> None:
    repo = tmp_path / "brca-kb"
    _init(repo)
    _ensure_suite(repo)
    assert not list((repo / "claims").glob("*/*.json")), "a fresh scaffold has no claims"
    res = _run_suite(repo)
    assert res.returncode == 0, res.stdout[-4000:] + res.stderr[-2000:]
    assert " passed" in res.stdout and "failed" not in res.stdout


def test_generated_validator_suite_follows_renamed_agents_and_checks_a_real_corpus(tmp_path: Path) -> None:
    repo = tmp_path / "brca-kb"
    _init(repo)
    raw = yaml.safe_load((repo / "khepri.yaml").read_text(encoding="utf-8"))
    raw["agents"]["extractor"] = "Scout"
    raw["agents"]["curator"] = "Arbiter"
    (repo / "khepri.yaml").write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    assert khepri_main(["init", str(repo), "--refresh", "--no-input", "--no-doctor"]) == 0
    _ensure_suite(repo)

    # The fixtures, with the renamed handles, become the corpus the corpus-wide tests check.
    rename = {"extractor": "scout", "curator": "arbiter"}
    for name in FIXTURES:
        claim = json.loads((HARNESS_SRC / "fixtures" / name).read_text(encoding="utf-8"))
        for event in claim["curation_history"]:
            event["agent"] = rename.get(event["agent"], event["agent"])
        (repo / "claims" / claim["status"] / f"{claim['claim_id']}.json").write_text(json.dumps(claim, indent=2))

    res = _run_suite(repo)
    assert res.returncode == 0, res.stdout[-4000:] + res.stderr[-2000:]
