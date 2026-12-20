"""End-to-end tests: scaffold a non-NF1 disease repo, validate, refresh, build Pages, and test git hooks."""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

import yaml

from khepri.cli import main as khepri_main
from khepri.config import load_config, save_config

FORBIDDEN_NF1_RE = re.compile(
    r"\b(nf1|neurofibromin|neurofibromatosis|gregory|graude|dirk|otto|archie|rey|kim|stan|emily|milo)\b",
    re.IGNORECASE,
)


def _init_tsc_repo(target: Path) -> None:
    rc = khepri_main(
        [
            "init",
            str(target),
            "--slug",
            "tsc-kb",
            "--disease",
            "Tuberous Sclerosis Complex",
            "--short-name",
            "TSC",
            "--repo",
            "example-org/tsc-kb",
            "--pi-name",
            "Jane Doe",
            "--pi-email",
            "jane@example.org",
            "--pi-github",
            "janedoe",
            "--mondo",
            "MONDO:0001734",
            "--omim",
            "OMIM:191100",
            "--genes",
            "TSC1",
            "TSC2",
        ]
    )
    assert rc == 0


def test_scaffold_validate_stats_pages_and_zero_nf1_leakage(tmp_path: Path) -> None:
    repo = tmp_path / "tsc-kb"
    _init_tsc_repo(repo)

    # 1. Zero NF1 or legacy named-agent leakage in the entire scaffolded repository
    text_suffixes = {".py", ".yaml", ".yml", ".json", ".md", ".sh", ".css", ".js", ".html", ".cypher", ".toml", ".cff"}
    leaks: list[str] = []
    for p in sorted(repo.rglob("*")):
        if not p.is_file() or p.suffix.lower() not in text_suffixes:
            continue
        txt = p.read_text(encoding="utf-8")
        for ln, line in enumerate(txt.splitlines(), 1):
            if FORBIDDEN_NF1_RE.search(line):
                leaks.append(f"{p.relative_to(repo)}:{ln}: {line.strip()[:100]}")
    assert not leaks, "NF1 leakage in scaffolded repo:\n" + "\n".join(leaks)

    # 2. Write a valid grounded accepted TSC claim using default generic agent handles
    claim = {
        "claim_id": "C0001",
        "pending_id": None,
        "claim_text": "TSC1 encodes hamartin, which associates with tuberin to suppress mTORC1 signaling.",
        "claim_type": "molecular_function",
        "evidence_strength": 4,
        "evidence_type": "ECO:0000181",
        "source_pmid": "PMID:9242607",
        "source_title": "Identification of the tuberous sclerosis gene TSC1 on chromosome 9q34",
        "source_year": 1997,
        "source_date": "1997-08-08",
        "status": "accepted",
        "agent_type": "text_mining_agent",
        "knowledge_level": "knowledge_assertion",
        "source_quote": "We identified a candidate gene, TSC1, on chromosome 9q34 encoding hamartin.",
        "semantic_triple": {
            "subject": "TSC1",
            "subject_id": "NCBIGene:7248",
            "predicate": "ENCODES",
            "object": "hamartin",
            "object_id": "UniProtKB:Q92574",
            "result_polarity": "positive",
        },
        "related_nodes": [
            {"label": "Gene", "identifier": "NCBIGene:7248", "edge_type": "HAS_SUBJECT"},
            {"label": "Protein", "identifier": "UniProtKB:Q92574", "edge_type": "HAS_OBJECT"},
        ],
        "curation_history": [
            {"event": "extracted", "date": "2026-06-01", "agent": "extractor"},
            {"event": "grounded", "date": "2026-06-01", "agent": "grounder"},
            {"event": "accepted", "date": "2026-06-02", "agent": "curator"},
        ],
    }
    (repo / "claims" / "accepted" / "C0001.json").write_text(json.dumps(claim, indent=2), encoding="utf-8")

    # 3. Validate, doctor, stats, pages
    assert khepri_main(["validate", "--repo-root", str(repo)]) == 0
    assert khepri_main(["doctor", "--repo-root", str(repo)]) == 0
    assert khepri_main(["stats", "--no-fetch", "--repo-root", str(repo)]) == 0

    readme = (repo / "README.md").read_text(encoding="utf-8")
    assert "| 1 | 1 | 0 | 1 |" in readme

    site_out = repo / "_site"
    assert khepri_main(["pages", "--repo-root", str(repo), "--output", str(site_out)]) == 0
    index_html = (site_out / "index.html").read_text(encoding="utf-8")
    assert "data:image/svg+xml," in index_html
    assert "Open TSC Knowledge Graph" in index_html
    assert index_html.count("kpi-card") == 5
    assert (site_out / "docs" / "logo.png").is_file()


def test_refresh_propagates_agent_renames_safely(tmp_path: Path) -> None:
    repo = tmp_path / "tsc-kb"
    _init_tsc_repo(repo)
    sentinel_readme = "# Custom PI README\nKeep me intact!\n"
    (repo / "README.md").write_text(sentinel_readme, encoding="utf-8")

    # Rename extractor -> Scout and curator -> Arbiter in khepri.yaml
    cfg_raw = yaml.safe_load((repo / "khepri.yaml").read_text(encoding="utf-8"))
    cfg_raw["agents"]["extractor"] = "Scout"
    cfg_raw["agents"]["curator"] = "Arbiter"
    (repo / "khepri.yaml").write_text(yaml.safe_dump(cfg_raw, sort_keys=False), encoding="utf-8")

    assert khepri_main(["init", str(repo), "--refresh"]) == 0

    # New handles exist; stale old handles removed
    assert (repo / ".hermes" / "profiles" / "scout" / "SOUL.md").is_file()
    assert (repo / ".hermes" / "profiles" / "arbiter" / "SOUL.md").is_file()
    assert not (repo / ".hermes" / "profiles" / "extractor").exists()
    assert not (repo / ".hermes" / "profiles" / "curator").exists()

    # Schema enum and contract accepted_by updated
    schema = json.loads((repo / "claims" / "schema.json").read_text(encoding="utf-8"))
    agents_enum = schema["properties"]["curation_history"]["items"]["properties"]["agent"]["enum"]
    assert "scout" in agents_enum and "arbiter" in agents_enum
    assert "extractor" not in agents_enum

    contract = yaml.safe_load(
        (repo / "scientific-governance" / "scientific-claim-rules" / "claim_contract.yaml").read_text(encoding="utf-8")
    )
    assert contract["curation_history"]["accepted_by"] == ["arbiter", "human"]

    # User-edited README untouched
    assert (repo / "README.md").read_text(encoding="utf-8") == sentinel_readme


def test_git_hooks_enforce_coauthor_and_protect_governance(tmp_path: Path) -> None:
    bare_origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", "-b", "main", str(bare_origin)], check=True, capture_output=True)

    repo = tmp_path / "tsc-kb"
    _init_tsc_repo(repo)

    # Initial PI commit and push to bare origin
    env_pi = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Jane Doe",
        "GIT_AUTHOR_EMAIL": "jane@example.org",
        "GIT_COMMITTER_NAME": "Jane Doe",
        "GIT_COMMITTER_EMAIL": "jane@example.org",
    }
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "remote", "add", "origin", str(bare_origin)], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "chore: initial scaffold"], cwd=repo, env=env_pi, check=True, capture_output=True)
    subprocess.run(["git", "push", "-u", "origin", "main"], cwd=repo, env=env_pi, check=True, capture_output=True)

    # Create a bot worktree via scripts/new_worktree.sh (installs commit-msg + pre-push hooks)
    res = subprocess.run(
        ["bash", "scripts/new_worktree.sh", "extractor", "extractor/test-1", "t1"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    )
    wt = tmp_path / "tsc-kb-extractor-t1"
    assert wt.is_dir(), res.stdout

    # Bot commit WITHOUT Co-authored-by trailer must be REFUSED
    (wt / "literature" / "note.txt").write_text("hello\n", encoding="utf-8")
    subprocess.run(["git", "add", "literature/note.txt"], cwd=wt, check=True)
    bad_commit = subprocess.run(
        ["git", "commit", "-m", "claim(extractor): missing trailer"],
        cwd=wt,
        capture_output=True,
        text=True,
    )
    assert bad_commit.returncode != 0
    assert "missing Co-authored-by trailer" in bad_commit.stderr

    # Bot commit WITH Co-authored-by trailer succeeds, and pushing non-protected path to main succeeds
    ok_commit = subprocess.run(
        ["git", "commit", "-m", "claim(extractor): add note\n\nCo-authored-by: Jane Doe <jane@example.org>"],
        cwd=wt,
        capture_output=True,
        text=True,
    )
    assert ok_commit.returncode == 0, ok_commit.stderr
    ok_push = subprocess.run(
        ["git", "push", "origin", "HEAD:refs/heads/main"],
        cwd=wt,
        capture_output=True,
        text=True,
    )
    assert ok_push.returncode == 0, ok_push.stderr

    # Direct push to main modifying protected khepri.yaml must be REFUSED by pre-push hook
    (wt / "khepri.yaml").write_text((wt / "khepri.yaml").read_text(encoding="utf-8") + "\n# edit\n", encoding="utf-8")
    subprocess.run(["git", "add", "khepri.yaml"], cwd=wt, check=True)
    subprocess.run(
        ["git", "commit", "-m", "chore(extractor): edit protected config\n\nCo-authored-by: Jane Doe <jane@example.org>"],
        cwd=wt,
        check=True,
        capture_output=True,
    )
    blocked_push = subprocess.run(
        ["git", "push", "origin", "HEAD:refs/heads/main"],
        cwd=wt,
        capture_output=True,
        text=True,
    )
    assert blocked_push.returncode != 0
    assert "changes protected harness/governance" in blocked_push.stderr
