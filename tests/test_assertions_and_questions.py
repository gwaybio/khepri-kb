"""Tests for the Assertion spine, Assertion IDs, LadybugDB Assertion compilation, Question QC, and review batching."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from khepri.cli import main as khepri_main
from khepri.core.assertion_ids import accept_assertion, propose_assertion, reject_assertion, return_assertion
from khepri.core.ladybug_builder import build_database, require_ladybug
from khepri.core.review_batch import coverage, review_curator
from khepri.core.stats import collect_assertion_stats, update_repo_stats


def _init_repo(target: Path) -> Path:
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
        ]
    )
    assert rc == 0
    return target


def _write_accepted_claim(repo: Path, cid: str, pmid: str, text: str) -> None:
    rec = {
        "claim_id": cid,
        "pending_id": None,
        "resurrected_from": None,
        "claim_text": text,
        "claim_type": "drug_response",
        "evidence_strength": 4,
        "evidence_type": "ECO:0000180",
        "source_pmid": pmid,
        "source_title": f"Study {pmid}",
        "source_year": 2020,
        "source_date": "2020-06-01",
        "status": "accepted",
        "related_nodes": [
            {"label": "Drug", "identifier": "CHEBI:68478", "edge_type": "HAS_SUBJECT"},
            {"label": "Disease", "identifier": "MONDO:0001734", "edge_type": "HAS_OBJECT"},
        ],
        "semantic_triple": {
            "subject": "everolimus",
            "subject_id": "CHEBI:68478",
            "predicate": "TREATS",
            "object": "Tuberous Sclerosis Complex",
            "object_id": "MONDO:0001734",
            "result_polarity": "positive",
        },
        "source_quote": f"Everolimus reduced lesion volume significantly in patients with TSC ({pmid}).",
        "curation_history": [
            {"event": "extracted", "date": "2026-01-01", "agent": "extractor"},
            {"event": "grounded", "date": "2026-01-01", "agent": "grounder"},
            {"event": "accepted", "date": "2026-01-02", "agent": "curator"},
        ],
        "agent_type": "text_mining_agent",
        "knowledge_level": "observation",
    }
    (repo / "claims" / "accepted" / f"{cid}.json").write_text(json.dumps(rec, indent=2) + "\n", encoding="utf-8")


def _sample_assertion_body() -> dict:
    return {
        "question": "Does everolimus reduce SEGA lesion volume in TSC patients?",
        "statement": "Everolimus reduces SEGA lesion volume in TSC patients across two independent clinical cohorts.",
        "scope": "Applies to pediatric and adult TSC patients with growing SEGA lesions; excludes non-TSC brain tumors.",
        "verdict": "established",
        "independent_study_count": 2,
        "argument": [
            {"claim_id": "C0001", "role": "supports", "contribution": "First independent clinical trial showing SEGA shrinkage."},
            {"claim_id": "C0002", "role": "supports", "contribution": "Second independent cohort replicating SEGA volume reduction."},
        ],
        "still_open": "Long-term durability after discontinuation remains under study.",
        "derivation": {
            "trigger": "asked_pi",
            "source_issue": 1,
            "corpus_commit": "abcdef1",
            "question_curies": ["CHEBI:68478", "MONDO:0001734"],
            "tools_run": [
                {
                    "method": "search",
                    "purpose": "primary",
                    "args": {"query": "everolimus SEGA TSC"},
                    "returned_claim_ids": ["C0001", "C0002"],
                },
                {
                    "method": "search",
                    "purpose": "counter_search",
                    "args": {"query": "everolimus failure progression SEGA"},
                    "returned_claim_ids": [],
                },
            ],
            "claims_read": ["C0001", "C0002"],
        },
    }


def test_assertion_lifecycle_validation_and_ladybug_compilation(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "tsc-kb")
    _write_accepted_claim(repo, "C0001", "PMID:20592201", "Everolimus reduced SEGA volume in a Phase 2 TSC trial.")
    _write_accepted_claim(repo, "C0002", "PMID:23158529", "Everolimus reduced SEGA volume in a Phase 3 randomized TSC trial.")

    pending_path = propose_assertion(_sample_assertion_body(), repo_root=repo)
    assert pending_path.is_file()
    pending_id = pending_path.stem

    return_assertion(pending_id, reason="Clarify comparator wording", repo_root=repo)
    accepted_path = accept_assertion(pending_id, repo_root=repo)
    assert accepted_path == repo / "assertions" / "accepted" / "established" / "A0001.json"
    assert not pending_path.exists()

    # Reject flow
    pending2 = propose_assertion(_sample_assertion_body(), repo_root=repo)
    rejected_path = reject_assertion(pending2.stem, reason="Duplicate of A0001", repo_root=repo)
    assert rejected_path == repo / "assertions" / "rejected" / "AR0001.json"

    # Stats update (two-tier Questions & Assertions + Verdicts)
    astats = collect_assertion_stats(repo)
    assert astats["accepted"] == 1 and astats["established"] == 1 and astats["pending"] == 0 and astats["rejected"] == 1
    update_repo_stats(repo, fetch=False)
    readme = (repo / "README.md").read_text(encoding="utf-8")
    assert "| 0 | 0 (0 / 0) | 1 | 0 | 1 |" in readme
    assert "| 1 | 0 | 0 | 0 | 0 | 1 |" in readme

    # LadybugDB compilation includes Assertion nodes & CITES_CLAIM edges
    lb = require_ladybug()
    db_path = repo / "knowledge-graph" / "tsc-kb.lbug"
    res = build_database(repo, db_path, apply=True, validate=False)
    assert res["ok"], res["checks"]
    assert res["counts"]["nodes by label"].get("Assertion") == 1
    assert res["counts"]["relationships by type"].get("CITES_CLAIM") == 2


def test_review_batch_coverage_and_curator_check() -> None:
    rows = [
        {"id": "aaaa1111", "decision": "accept", "reason": "Supported by quote"},
        {"id": "bbbb2222", "decision": "reject", "reason": "Out of scope"},
    ]
    held, missing = coverage(["aaaa1111", "bbbb2222"], rows)
    assert held == [] and missing == []

    unsettled, problem = review_curator(
        ["aaaa1111", "bbbb2222"],
        {
            "status": "ok",
            "dispositions": rows,
            "accepted_ids": ["C0001"],
            "rejected_ids": ["R0001"],
            "commit_sha": "1234567",
        },
    )
    assert unsettled == [] and problem is None


def test_update_stats_workflow_bash_syntax_and_coauthor_continuation(tmp_path: Path) -> None:
    """Guard against missing line-continuation backslashes in update-stats.yml (regression)."""
    import subprocess
    import yaml

    repo = _init_repo(tmp_path / "tsc-kb")
    wf = yaml.safe_load((repo / ".github" / "workflows" / "update-stats.yml").read_text(encoding="utf-8"))
    for step in wf["jobs"]["update-stats"]["steps"]:
        script = step.get("run")
        if script:
            # Strip GitHub expressions before checking shell syntax with bash -n
            cleaned = script.replace("${{ inputs.fast_stats_only }}", "false")
            res = subprocess.run(["bash", "-n"], input=cleaned, text=True, capture_output=True, check=False)
            assert res.returncode == 0, f"Invalid bash in step {step.get('name')}: {res.stderr}"
            if "git commit" in script:
                assert '-m "chore(stats): update knowledge base progress $(date -u +%Y-%m-%d)" \\' in script
                assert '-m "Co-authored-by: Jane Doe <jane@example.org>"' in script


def test_queue_cited_handles_empty_stdout_and_rate_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """queue_cited_pmids must not raise IndexError when gh returns empty stdout or rate-limit errors."""
    import subprocess
    from khepri.config import load_config
    from khepri.core.queue import queue_cited_pmids

    repo = _init_repo(tmp_path / "tsc-kb")
    cfg = load_config(repo)
    calls: list[str] = []

    def fake_run(cmd, **kwargs):
        if cmd[:3] != ["gh", "issue", "create"]:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="")
        calls.append(cmd[4])  # title
        if len(calls) == 1:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="You have exceeded a secondary rate limit")

    monkeypatch.setattr("khepri.core.queue.subprocess.run", fake_run)
    res = queue_cited_pmids(
        ["11111111", "22222222", "33333333"],
        repo_root=repo,
        cfg=cfg,
        issues=[],
        fetch=False,
        sleep_seconds=0.0,
        verifier=lambda p: {"pmid": p, "title": f"Paper {p}", "authors": "Smith A", "year": 2024, "journal": "Test", "pmcid": f"PMC{p}"},
    )
    assert res["created"] == []
    assert len(res["skipped_errors"]) == 2
    assert "empty stdout" in res["skipped_errors"][0]["error"]
    assert "secondary rate limit" in res["skipped_errors"][1]["error"]
    # Stopped after hitting secondary rate limit instead of trying the 3rd PMID
    assert len(calls) == 2


def test_queue_cited_scope_check_filters_flagged_drift(tmp_path: Path) -> None:
    """require_in_scope=True skips papers classified as flagged_drift before opening issues."""
    from khepri.config import ScopeDriftConfig, load_config, save_config
    from khepri.core.queue import queue_cited_pmids

    repo = _init_repo(tmp_path / "tsc-kb")
    cfg = load_config(repo)
    cfg.disease.scope_drift = ScopeDriftConfig(core_keywords=["tuberous sclerosis", "TSC1", "TSC2"])
    save_config(cfg, repo / "khepri.yaml")

    titles = {
        "11111111": "Everolimus reduces SEGA volume in tuberous sclerosis complex",
        "22222222": "Essential roles of snap-29 in C. elegans organellar trafficking",
    }
    res = queue_cited_pmids(
        ["11111111", "22222222"],
        repo_root=repo,
        cfg=cfg,
        issues=[],
        fetch=False,
        dry_run=True,
        require_in_scope=True,
        sleep_seconds=0.0,
        verifier=lambda p: {"pmid": p, "title": titles[p], "authors": "Smith A", "year": 2024, "journal": "Test", "pmcid": f"PMC{p}"},
    )
    assert [c["pmid"] for c in res["created"]] == ["11111111"]
    assert [s["pmid"] for s in res["skipped_out_of_scope"]] == ["22222222"]



