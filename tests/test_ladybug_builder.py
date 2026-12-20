"""Tests for the LadybugDB graph backend (khepri.core.ladybug_builder)."""
from __future__ import annotations

import builtins
import json
from pathlib import Path

import pytest

from khepri.cli import main as khepri_main
from khepri.core import ladybug_builder as LB

lb = pytest.importorskip("ladybug")

SEED = """\
// Seed entities and edges (Neo4j syntax the builder must adapt)
MERGE (g:Gene {id: 'NCBIGene:7249'}) SET g += {symbol: 'TSC2', chromosome: '16p13.3'};
MERGE (p:Protein {id: 'UniProtKB:P49815'}) SET p.name = 'tuberin', p.function_summary = 'tmp';
MATCH (p:Protein {id: 'UniProtKB:P49815'}) REMOVE p.function_summary;
MERGE (d:Disease {id: 'MONDO:0001734'}) SET d.name = 'tuberous sclerosis complex';
MATCH (g:Gene {id: 'NCBIGene:7249'}), (p:Protein {id: 'UniProtKB:P49815'}) CREATE (g)-[:ENCODES]->(p);
MATCH (g:Gene {id: 'NCBIGene:7249'}), (d:Disease {id: 'MONDO:0001734'})
  CREATE (g)-[:GENE_ASSOCIATED_WITH_CONDITION {opposing_claim_count: 0}]->(d);
"""


def _claim(cid: str, text: str, pmid: str, triple: dict | None, nodes: list[dict]) -> dict:
    c = {
        "claim_id": cid,
        "pending_id": None,
        "claim_text": text,
        "claim_type": "molecular_function",
        "evidence_strength": 4,
        "evidence_type": "ECO:0000181",
        "source_pmid": pmid,
        "source_title": "Identification of the tuberous sclerosis gene TSC1 on chromosome 9q34",
        "source_year": 1997,
        "source_date": "1997-08-08",
        "status": "accepted",
        "agent_type": "text_mining_agent",
        "knowledge_level": "knowledge_assertion",
        "source_quote": "We identified a candidate gene, TSC1, on chromosome 9q34 encoding hamartin.",
        "related_nodes": nodes,
        "curation_history": [
            {"event": "extracted", "date": "2026-06-01", "agent": "extractor"},
            {"event": "grounded", "date": "2026-06-01", "agent": "grounder"},
            {"event": "accepted", "date": "2026-06-02", "agent": "curator"},
        ],
    }
    if triple:
        c["semantic_triple"] = triple
    return c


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
    c1 = _claim(
        "C0001",
        "TSC1 encodes hamartin, which associates with tuberin to suppress mTORC1 signaling.",
        "PMID:9242607",
        {
            "subject": "TSC1", "subject_id": "NCBIGene:7248", "predicate": "ENCODES",
            "object": "hamartin", "object_id": "UniProtKB:Q92574", "result_polarity": "positive",
        },
        [
            {"label": "Gene", "identifier": "NCBIGene:7248", "edge_type": "HAS_SUBJECT"},
            {"label": "Protein", "identifier": "UniProtKB:Q92574", "edge_type": "HAS_OBJECT"},
        ],
    )
    c1["notes"] = 'Line one.\nLine two, with commas and "quotes".'
    c2 = _claim(
        "C0002",
        "TSC2 encodes tuberin, a GTPase activating protein for RHEB.",
        "PMID:9242607",
        {
            "subject": "TSC2", "subject_id": "NCBIGene:7249", "predicate": "ENCODES",
            "object": "tuberin", "object_id": "UniProtKB:P49815", "result_polarity": "positive",
        },
        [
            {"label": "Gene", "identifier": "NCBIGene:7249", "edge_type": "HAS_SUBJECT"},
            {"label": "Protein", "identifier": "UniProtKB:P49815", "edge_type": "HAS_OBJECT"},
        ],
    )
    for c in (c1, c2):
        (acc / f"{c['claim_id']}.json").write_text(json.dumps(c, indent=2), encoding="utf-8")
    (root / "knowledge-graph" / "seeds" / "01_core.cypher").write_text(SEED, encoding="utf-8")
    with (root / "knowledge-graph" / "seeds" / "entity_names.csv").open("a", encoding="utf-8") as fh:
        fh.write("NCBIGene:7248,TSC1\nUniProtKB:Q92574,hamartin\n")
    assert khepri_main(["validate", "--repo-root", str(root)]) == 0
    return root


def _open(path: Path):
    db = lb.Database(str(path), read_only=True)
    return db, lb.Connection(db)


def test_default_output_path_uses_slug(tmp_path: Path) -> None:
    assert LB.default_output(tmp_path, "tsc-kb") == tmp_path.resolve() / "knowledge-graph" / "tsc-kb.lbug"
    with pytest.raises(ValueError):
        LB.default_output(tmp_path, "../evil")


def test_adapt_seed_statement() -> None:
    assert LB.adapt_seed_statement("MATCH (n:X) REMOVE n.a, n.b") == "MATCH (n:X) SET n.a = NULL, n.b = NULL"
    out = LB.adapt_seed_statement("MERGE (g:Gene {id: 'x'}) SET g += {symbol: 'A, B', n: [1, 2]} RETURN g")
    assert out == "MERGE (g:Gene {id: 'x'}) SET g.symbol = 'A, B', g.n = [1, 2] RETURN g"


def test_dry_run_runs_checks_and_writes_nothing(repo: Path, capsys) -> None:
    out = repo / "knowledge-graph" / "tsc-kb.lbug"
    assert LB.run_build_ladybug(repo, slug="tsc-kb") == 0
    text = capsys.readouterr().out
    assert "DRY RUN" in text and "FAIL" not in text
    assert not out.exists()
    assert not list((repo / "knowledge-graph").glob(".khepri_lbug_build_*"))


def test_apply_builds_verified_graph(repo: Path, capsys) -> None:
    out = repo / "knowledge-graph" / "tsc-kb.lbug"
    assert LB.run_build_ladybug(repo, slug="tsc-kb", apply=True) == 0
    text = capsys.readouterr().out
    assert f"WROTE {out}" in text
    assert text.count("  OK  ") == 10 and "FAIL" not in text
    assert out.is_file()
    assert not list(out.parent.glob(".khepri_lbug_build_*"))

    db, conn = _open(out)
    try:
        q = lambda s, p=None: conn.execute(s, p or {}).get_all()  # noqa: E731
        assert q("MATCH (g:Gene) RETURN g.id, g.symbol ORDER BY g.id") == [
            ["NCBIGene:7248", "TSC1"],
            ["NCBIGene:7249", "TSC2"],
        ]
        # seed REMOVE adapted to SET NULL; seed edge coalesced with the claim's summary edge
        assert q("MATCH (p:Protein {id: 'UniProtKB:P49815'}) RETURN p.function_summary") == [[None]]
        assert q(
            "MATCH (:Gene {id: 'NCBIGene:7249'})-[r:ENCODES]->(:Protein) "
            "RETURN r.claim_ids, r.result_polarity, r.biolink_predicate"
        ) == [[["C0002"], "positive", "biolink:has_gene_product"]]
        # seed edge: default polarity + biolink stamp; edge_properties from edge_constraints.yaml are columns
        assert q(
            "MATCH ()-[r:GENE_ASSOCIATED_WITH_CONDITION]->() "
            "RETURN r.result_polarity, r.opposing_claim_count, r.biolink_predicate, r.claim_ids"
        ) == [["positive", 0, "biolink:gene_associated_with_condition", None]]
        assert q("MATCH (c:Claim {claim_id: 'C0001'})-[:EXTRACTED_FROM]->(p:Publication) RETURN c.notes, p.pmid") == [
            ['Line one.\nLine two, with commas and "quotes".', "9242607"]
        ]
        assert q("MATCH (c:Claim)-[:HAS_SUBJECT|HAS_OBJECT]->(e) RETURN count(*)") == [[4]]
        assert q("MATCH (c:Counter {name: 'claim_id'}) RETURN c.value") == [[2]]
        assert q("MATCH (c:Claim {claim_id: 'C0001'}) RETURN c.reinforced_by") == [[[]]]
    finally:
        conn.close()
        db.close()


def test_check_equals_fresh_build_then_detects_drift(repo: Path, capsys) -> None:
    out = repo / "knowledge-graph" / "tsc-kb.lbug"
    assert LB.run_build_ladybug(repo, slug="tsc-kb", apply=True) == 0
    mtime = out.stat().st_mtime_ns
    assert LB.run_build_ladybug(repo, slug="tsc-kb", check=True) == 0
    assert "existing .lbug equals fresh build: True" in capsys.readouterr().out

    f = repo / "claims" / "accepted" / "C0002.json"
    j = json.loads(f.read_text(encoding="utf-8"))
    j["claim_text"] += " Drift sentinel."
    f.write_text(json.dumps(j, indent=2), encoding="utf-8")
    res = LB.check_database(repo, out)
    assert res["ok"] is False and res["same"] is False
    assert res["diff"]["nodes"]["only_in_existing"] >= 1
    assert LB.run_build_ladybug(repo, slug="tsc-kb", check=True) == 1
    assert out.stat().st_mtime_ns == mtime  # --check never writes


def test_check_missing_file_fails(repo: Path, capsys) -> None:
    assert LB.run_build_ladybug(repo, slug="tsc-kb", check=True) == 1
    assert "does not exist" in capsys.readouterr().err


def test_failing_check_leaves_existing_file_untouched(repo: Path, monkeypatch, capsys) -> None:
    out = repo / "knowledge-graph" / "tsc-kb.lbug"
    assert LB.run_build_ladybug(repo, slug="tsc-kb", apply=True) == 0
    before = out.read_bytes()

    real = LB.verify_graph

    def broken(conn, plan):
        res = real(conn, plan)
        return [(n, False if i == 0 else ok, d) for i, (n, ok, d) in enumerate(res)]

    monkeypatch.setattr(LB, "verify_graph", broken)
    (repo / "claims" / "accepted" / "C0002.json").unlink()
    assert LB.run_build_ladybug(repo, slug="tsc-kb", apply=True) == 1
    assert "NOT WRITTEN" in capsys.readouterr().out
    assert out.read_bytes() == before
    assert not list(out.parent.glob(".khepri_lbug_build_*"))


def test_seed_with_undeclared_property_is_a_build_error(repo: Path, capsys) -> None:
    (repo / "knowledge-graph" / "seeds" / "02_bad.cypher").write_text(
        "MERGE (g:Gene {id: 'NCBIGene:1'}) SET g.not_in_schema = 'x';\n", encoding="utf-8"
    )
    assert LB.run_build_ladybug(repo, slug="tsc-kb", apply=True) == 1
    assert "02_bad.cypher" in capsys.readouterr().err
    assert not (repo / "knowledge-graph" / "tsc-kb.lbug").exists()


def test_fts_index_and_check_ignores_it(repo: Path, tmp_path: Path) -> None:
    out = tmp_path / "custom" / "graph.lbug"
    assert LB.run_build_ladybug(repo, slug="tsc-kb", output=out, apply=True, fts=True) == 0
    assert LB.run_build_ladybug(repo, slug="tsc-kb", output=out, check=True) == 0
    db, conn = _open(out)
    try:
        conn.execute("LOAD fts")
        rows = conn.execute(
            "CALL QUERY_FTS_INDEX('Claim', 'claim_text_idx', $q) RETURN node.claim_id, score ORDER BY score DESC",
            {"q": "hamartin"},
        ).get_all()
        assert [r[0] for r in rows] == ["C0001"]
    finally:
        conn.close()
        db.close()


def test_missing_extra_gives_install_hint(repo: Path, monkeypatch, capsys) -> None:
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "ladybug" or name.startswith("ladybug."):
            raise ImportError("No module named 'ladybug'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    with pytest.raises(LB.LadybugUnavailable, match="uv sync --extra ladybug"):
        LB.require_ladybug()
    assert LB.run_build_ladybug(repo, slug="tsc-kb", apply=True) == 1
    assert "uv sync --extra ladybug" in capsys.readouterr().err
