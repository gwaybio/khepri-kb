"""Offline tests for khepri.core.entity_names (network calls are mocked)."""
from __future__ import annotations

import csv
import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from khepri.cli import main as khepri_main
from khepri.core import entity_names as EN

SEED = """\
MERGE (g:Gene {id: 'NCBIGene:7249'}) SET g += {symbol: 'TSC2', chromosome: '16p13.3'};
MERGE (d:Disease {id: 'MONDO:0001734'}) SET d.name = 'tuberous sclerosis complex';
"""


def _mock_resp(status_code: int, payload: dict | None = None):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = payload or {}
    if status_code >= 400:
        r.raise_for_status.side_effect = RuntimeError(f"HTTP {status_code}")
    return r


def _claim(cid: str, triple: dict, nodes: list[dict]) -> dict:
    return {
        "claim_id": cid,
        "claim_text": "placeholder",
        "source_pmid": "PMID:9242607",
        "source_date": "1997-08-08",
        "status": "accepted",
        "semantic_triple": triple,
        "related_nodes": nodes,
    }


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "tsc-kb"
    rc = khepri_main(
        [
            "init", str(root), "--slug", "tsc-kb", "--disease", "Tuberous Sclerosis Complex",
            "--short-name", "TSC", "--repo", "o/tsc-kb", "--pi-name", "Jane Doe",
            "--pi-email", "j@x.org", "--pi-github", "jd",
        ]
    )
    assert rc == 0
    acc = root / "claims" / "accepted"
    claims = [
        _claim(
            "C0001",
            {"subject_id": "NCBIGene:7248", "predicate": "ENCODES", "object_id": "UniProtKB:Q92574"},
            [
                {"label": "Gene", "identifier": "NCBIGene:7248", "edge_type": "HAS_SUBJECT"},
                {"label": "Protein", "identifier": "UniProtKB:Q92574", "edge_type": "HAS_OBJECT"},
            ],
        ),
        _claim(
            "C0002",
            {"subject_id": "NCBIGene:7249", "predicate": "ENCODES", "object_id": "UniProtKB:P49815"},
            [
                {"label": "Gene", "identifier": "NCBIGene:7249", "edge_type": "HAS_SUBJECT"},
                {"label": "Protein", "identifier": "UniProtKB:P49815", "edge_type": "HAS_OBJECT"},
            ],
        ),
    ]
    for c in claims:
        (acc / f"{c['claim_id']}.json").write_text(json.dumps(c, indent=2), encoding="utf-8")
    (root / "knowledge-graph" / "seeds" / "01_core.cypher").write_text(SEED, encoding="utf-8")
    with (root / "knowledge-graph" / "seeds" / "entity_names.csv").open("a", encoding="utf-8") as fh:
        fh.write("ZZZ:0001,PreservedCustomName\nNCBIGene:7248,TSC1\n")
    return root


def test_resolve_via_sri_extracts_labels_and_handles_batch_error():
    sess = MagicMock()
    sess.post.side_effect = [
        _mock_resp(
            200,
            {
                "NCBIGene:7157": {"id": {"identifier": "NCBIGene:7157", "label": "TP53"}},
                "HP:0001250": {"id": {"identifier": "HP:0001250"}, "equivalent_identifiers": [{"label": "Seizure"}]},
                "UMLS:UNKNOWN": None,
            },
        ),
        RuntimeError("transient timeout"),
    ]
    got = EN.resolve_via_sri(
        ["NCBIGene:7157", "HP:0001250", "UMLS:UNKNOWN", "MONDO:0005015"], batch_size=3, session=sess
    )
    assert got == {"NCBIGene:7157": "TP53", "HP:0001250": "Seizure"}
    assert sess.post.call_count == 2


def test_fallback_resolvers_cellosaurus_uniprot_ols4():
    sess = MagicMock()
    sess.get.return_value = _mock_resp(
        200, {"Cellosaurus": {"cell-line-list": [{"name-list": [{"type": "identifier", "value": "HeLa"}]}]}}
    )
    assert EN.resolve_via_cellosaurus("CVCL_0030", session=sess) == "HeLa"

    sess_u = MagicMock()
    sess_u.get.return_value = _mock_resp(
        200, {"proteinDescription": {"recommendedName": {"fullName": {"value": "Hamartin"}}}}
    )
    assert EN.resolve_via_uniprot("UniProtKB:Q92574", session=sess_u) == "Hamartin"

    sess_o = MagicMock()
    sess_o.get.return_value = _mock_resp(200, {"_embedded": {"terms": [{"label": "Seizure"}]}})
    assert EN.resolve_via_ols4("HP:0001250", session=sess_o) == "Seizure"

    sess_404 = MagicMock()
    sess_404.get.return_value = _mock_resp(404)
    assert EN.resolve_via_uniprot("UniProtKB:NOPE", session=sess_404) is None

    sess_err = MagicMock()
    sess_err.get.side_effect = RuntimeError("offline")
    assert EN.resolve_via_ols4("HP:0001250", session=sess_err) is None
    assert EN.resolve_via_cellosaurus("CVCL_0030", session=sess_err) is None
    assert EN.resolve_via_uniprot("UniProtKB:Q92574", session=sess_err) is None
    # Wrong prefixes never hit the network.
    assert EN.resolve_via_cellosaurus("HP:0001250", session=sess_err) is None
    assert EN.resolve_via_uniprot("HP:0001250", session=sess_err) is None


def test_resolve_missing_names_sri_then_fallbacks(monkeypatch):
    monkeypatch.setattr(EN, "resolve_via_sri", lambda curies, **k: {"NCBIGene:7157": "TP53"})
    monkeypatch.setattr(EN, "resolve_via_uniprot", lambda c, **k: "Hamartin")
    monkeypatch.setattr(EN, "resolve_via_cellosaurus", lambda c, **k: None)
    monkeypatch.setattr(EN, "resolve_via_ols4", lambda c, **k: pytest.fail("OLS4 not expected"))
    got, counts = EN.resolve_missing_names(
        [("NCBIGene:7157", "Gene"), ("UniProtKB:Q92574", "Protein"), ("CVCL_0030", "CellLine")], workers=2
    )
    assert got == {
        ("NCBIGene:7157", "Gene"): ("TP53", "sri"),
        ("UniProtKB:Q92574", "Protein"): ("Hamartin", "uniprot"),
    }
    assert counts == {"sri": 1, "cellosaurus": 0, "uniprot": 1, "ols4": 0}


def test_find_missing_skips_csv_and_seed_names(repo: Path):
    fields, existing, missing, total = EN.find_missing_entities(repo)
    assert fields == ["id", "name"]
    assert set(existing) == {"ZZZ:0001", "NCBIGene:7248"}
    # NCBIGene:7249 is named in the seed (map form `+= {symbol: ...}`), 7248 in the CSV.
    assert missing == [("UniProtKB:P49815", "Protein"), ("UniProtKB:Q92574", "Protein")]
    assert total == 4


def test_refresh_dry_run_then_apply_preserves_and_sorts(repo: Path, monkeypatch, capsys):
    def _fake_resolve(missing, *, batch_size=250, workers=8):
        out = {(i, lbl): (f"NameFor_{i}", "sri") for i, lbl in missing}
        return out, {"sri": len(out), "cellosaurus": 0, "uniprot": 0, "ols4": 0}

    monkeypatch.setattr(EN, "resolve_missing_names", _fake_resolve)
    csv_path = repo / "knowledge-graph" / "seeds" / "entity_names.csv"
    before = csv_path.read_text(encoding="utf-8")

    assert EN.main(["--repo-root", str(repo)]) == 0
    out = capsys.readouterr().out
    assert "would add: UniProtKB:P49815,NameFor_UniProtKB:P49815" in out
    assert "DRY RUN" in out
    assert csv_path.read_text(encoding="utf-8") == before

    assert EN.main(["--repo-root", str(repo), "--apply"]) == 0
    rows = list(csv.DictReader(csv_path.open(encoding="utf-8")))
    assert [r["id"] for r in rows] == sorted(r["id"] for r in rows)
    assert {"id": "ZZZ:0001", "name": "PreservedCustomName"} in rows
    assert {"id": "NCBIGene:7248", "name": "TSC1"} in rows
    assert len(rows) == 4
    assert csv_path.read_text(encoding="utf-8").startswith("id,name\n")
    assert "\r" not in csv_path.read_text(encoding="utf-8")

    # Second run: nothing left to resolve, file unchanged.
    after = csv_path.read_text(encoding="utf-8")
    rep = EN.refresh_entity_names(repo, apply=True)
    assert rep["missing_before"] == 0 and rep["newly_resolved"] == 0
    assert csv_path.read_text(encoding="utf-8") == after


def test_refresh_keeps_optional_label_column(repo: Path, monkeypatch):
    csv_path = repo / "knowledge-graph" / "seeds" / "entity_names.csv"
    csv_path.write_text("id,label,name\nZZZ:0001,Gene,Kept\n", encoding="utf-8")
    monkeypatch.setattr(
        EN,
        "resolve_missing_names",
        lambda missing, **k: ({missing[0]: ("X", "sri")}, {"sri": 1, "cellosaurus": 0, "uniprot": 0, "ols4": 0}),
    )
    EN.refresh_entity_names(repo, apply=True)
    rows = list(csv.DictReader(csv_path.open(encoding="utf-8")))
    assert rows[0] == {"id": "NCBIGene:7248", "label": "Gene", "name": "X"}
    assert rows[1] == {"id": "ZZZ:0001", "label": "Gene", "name": "Kept"}


def test_bad_claim_plan_returns_error(repo: Path, capsys):
    bad = repo / "claims" / "accepted" / "C0003.json"
    bad.write_text(json.dumps({"claim_id": "C0003", "status": "pending"}), encoding="utf-8")
    assert EN.run_refresh_entity_names(repo) == 1
    assert "cannot compute the graph plan" in capsys.readouterr().err
