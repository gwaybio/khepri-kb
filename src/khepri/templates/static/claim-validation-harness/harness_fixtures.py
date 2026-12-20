"""Shared helpers for the claim-validator tests in this directory (khepri-owned).

The fixtures under fixtures/ use khepri's default agent handles (extractor, grounder, verifier,
curator, ...). A repository may rename its agents in khepri.yaml; `load_fixture` maps the default
handles to the configured ones so the same tests run unchanged in every repository.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
FIXTURES = HERE / "fixtures"

DEFAULT_HANDLES = {
    "orchestrator": "orchestrator", "extractor": "extractor", "grounder": "grounder", "verifier": "verifier",
    "curator": "curator", "statistician": "statistician", "graph_builder": "graph-builder",
    "infra_engineer": "infra-engineer", "devops": "devops",
}


def _configured_handles() -> dict[str, str]:
    """role -> handle as khepri.yaml configures them (khepri-kb is a dependency of every generated repo)."""
    handles = dict(DEFAULT_HANDLES)
    if not (REPO / "khepri.yaml").is_file():
        return handles
    try:
        from khepri.config import load_config
    except ImportError:  # khepri-kb not installed: read the handles straight from khepri.yaml
        agents = (yaml.safe_load((REPO / "khepri.yaml").read_text(encoding="utf-8")) or {}).get("agents") or {}
        for role, spec in agents.items():
            if role in handles and isinstance(spec, dict) and spec.get("handle"):
                handles[role] = spec["handle"]
        return handles
    for role, agent in load_config(REPO).agents.items():
        handles[role] = agent.handle
    return handles


AGENT = _configured_handles()
EXTRACTOR, GROUNDER, VERIFIER, CURATOR = AGENT["extractor"], AGENT["grounder"], AGENT["verifier"], AGENT["curator"]
_RENAME = {DEFAULT_HANDLES[r]: AGENT[r] for r in DEFAULT_HANDLES}


def load_fixture(name: str) -> dict:
    """A fixture claim with its curation_history agents mapped to this repository's handles."""
    claim = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    for event in claim.get("curation_history") or []:
        event["agent"] = _RENAME.get(event.get("agent"), event.get("agent"))
    return claim


def pending_from_accepted(accepted: dict) -> dict:
    """A grounded pending claim built from an accepted fixture (never read from claims/pending/)."""
    return {**copy.deepcopy(accepted), "status": "pending", "claim_id": None, "pending_id": "035270cb",
            "curation_history": copy.deepcopy(accepted["curation_history"][:1])}


def corpus_files() -> list[Path]:
    """Every claim file in this repository's claims/<folder>/ directories."""
    return sorted((REPO / "claims").glob("*/*.json"))


def seed_corpus(cv, monkeypatch, tmp_path: Path) -> int:
    """Point the validator at the real corpus, or at a one-claim corpus when the repository has no claims yet.

    Returns the number of claim files the validator will see.
    """
    files = corpus_files()
    if files:
        return len(files)
    dirs = {}
    for name in ("pending", "secondary", "accepted", "rejected"):
        dirs[name] = tmp_path / "claims" / name
        dirs[name].mkdir(parents=True)
    (dirs["accepted"] / "C0001.json").write_text(json.dumps(load_fixture("accepted_encodes.json")))
    for attr, name in (("PENDING_DIR", "pending"), ("SECONDARY_DIR", "secondary"),
                       ("ACCEPTED_DIR", "accepted"), ("REJECTED_DIR", "rejected")):
        monkeypatch.setattr(cv, attr, dirs[name])
    return 1
