"""Offline tests for the README graph stats row and the % of all disease PubMed papers (khepri.core.stats).

`write_graph_repo` is shared with tests/test_graph_plots.py.
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from khepri.cli import main as khepri_main
from khepri.config import DiseaseConfig, KhepriConfig, ProjectConfig
from khepri.core import stats as S
from khepri.core.graph_builder import load_inputs, make_plan

NAMES = {
    "NCBIGene:7248": "TSC1", "NCBIGene:7249": "TSC2", "NCBIGene:2475": "MTOR", "NCBIGene:6009": "RHEB",
    "UniProtKB:Q92574": "hamartin", "UniProtKB:P49815": "tuberin", "UniProtKB:P42345": "mTOR kinase",
    "UniProtKB:Q15382": "Rheb GTPase", "REACT:R-HSA-165159": "mTOR signalling",
    "MONDO:0001734": "tuberous sclerosis complex", "HP:0001250": "Seizure", "HP:0009720": "Adenoma sebaceum",
    "HP:0000155": "Oral ulcer", "HP:0100804": "Ungual fibroma", "CHEBI:68478": "everolimus",
    "CHEBI:9168": "sirolimus",
}
LABELS = {
    "NCBIGene": "Gene", "UniProtKB": "Protein", "REACT": "Pathway", "GO": "Pathway", "MONDO": "Disease",
    "HP": "Phenotype", "CHEBI": "Drug",
}
TRIPLES = [
    ("NCBIGene:7248", "ENCODES", "UniProtKB:Q92574", "positive"),
    ("NCBIGene:7249", "ENCODES", "UniProtKB:P49815", "positive"),
    ("NCBIGene:2475", "ENCODES", "UniProtKB:P42345", "positive"),
    ("NCBIGene:6009", "ENCODES", "UniProtKB:Q15382", "positive"),
    ("UniProtKB:P49815", "INHIBITS", "UniProtKB:Q15382", "positive"),
    ("UniProtKB:Q15382", "ACTIVATES", "UniProtKB:P42345", "positive"),
    ("UniProtKB:P42345", "ACTIVATES", "GO:0031929", "positive"),
    ("UniProtKB:Q92574", "INHIBITS", "REACT:R-HSA-165159", "positive"),
    ("NCBIGene:7248", "GENE_ASSOCIATED_WITH_CONDITION", "MONDO:0001734", "positive"),
    ("NCBIGene:7249", "GENE_ASSOCIATED_WITH_CONDITION", "MONDO:0001734", "positive"),
    ("MONDO:0001734", "HAS_PHENOTYPE", "HP:0001250", "positive"),
    ("MONDO:0001734", "HAS_PHENOTYPE", "HP:0009720", "positive"),
    ("MONDO:0001734", "HAS_PHENOTYPE", "HP:0100804", "positive"),
    ("CHEBI:68478", "TREATS", "MONDO:0001734", "positive"),
    ("CHEBI:68478", "TREATS", "MONDO:0001734", "positive"),
    ("CHEBI:68478", "INHIBITS", "UniProtKB:P42345", "positive"),
    ("CHEBI:9168", "INHIBITS", "UniProtKB:P42345", "positive"),
    ("CHEBI:9168", "TREATS", "HP:0009720", "positive"),
    ("CHEBI:68478", "HAS_ADVERSE_EVENT", "HP:0000155", "positive"),
    ("CHEBI:9168", "TREATS", "HP:0001250", "negative"),
]
SEED = """\
MERGE (p:Pathway {id: 'GO:0031929'}) SET p.name = 'TOR signaling';
MERGE (g:Gene {id: 'NCBIGene:7249'}) SET g.symbol = 'TSC2';
MATCH (g:Gene {id: 'NCBIGene:7249'}), (p:Pathway {id: 'GO:0031929'}) MERGE (g)-[:PART_OF]->(p);
"""


def _label(curie: str) -> str:
    return LABELS[curie.split(":", 1)[0]]


def write_graph_repo(root: Path) -> Path:
    """Scaffold a disease repo and add accepted triple claims, seeds and entity names."""
    rc = khepri_main([
        "init", str(root), "--slug", "tsc-kb", "--disease", "Tuberous Sclerosis Complex", "--short-name", "TSC",
        "--repo", "o/tsc-kb", "--pi-name", "Jane Doe", "--pi-email", "j@x.org", "--pi-github", "jd",
    ])
    assert rc == 0
    acc = root / "claims" / "accepted"
    for i, (s, p, o, pol) in enumerate(TRIPLES, start=1):
        cid = f"C{i:04d}"
        claim = {
            "claim_id": cid, "status": "accepted", "claim_text": f"{s} {p} {o}",
            "source_pmid": f"PMID:{9242600 + i % 5}", "source_date": "1997-08-08",
            "semantic_triple": {"subject_id": s, "predicate": p, "object_id": o, "result_polarity": pol},
            "related_nodes": [
                {"label": _label(s), "identifier": s, "edge_type": "HAS_SUBJECT"},
                {"label": _label(o), "identifier": o, "edge_type": "HAS_OBJECT"},
            ],
        }
        (acc / f"{cid}.json").write_text(json.dumps(claim), encoding="utf-8")
    seeds = root / "knowledge-graph" / "seeds"
    (seeds / "01_core.cypher").write_text(SEED, encoding="utf-8")
    with (seeds / "entity_names.csv").open("a", encoding="utf-8") as fh:
        for ident, name in NAMES.items():
            if ident != "NCBIGene:7249":  # name comes from the seed file
                fh.write(f"{ident},{name}\n")
    return root


def _cfg(query: str = "") -> KhepriConfig:
    return KhepriConfig(
        project=ProjectConfig(
            slug="tsc-kb", github_repo="example-org/tsc-kb", pi_name="Jane Doe", pi_email="jane@example.org",
            pi_github="janedoe",
        ),
        disease=DiseaseConfig(name="Tuberous Sclerosis Complex", short_name="TSC", pubmed_query=query),
    )


def test_disease_pubmed_query_falls_back_to_mesh_or_text() -> None:
    assert S.disease_pubmed_query(_cfg('"Tuberous Sclerosis"[MeSH]')) == '"Tuberous Sclerosis"[MeSH]'
    assert S.disease_pubmed_query(_cfg()) == '"Tuberous Sclerosis Complex"[MeSH Terms] OR "Tuberous Sclerosis Complex"'


def test_format_papers_processed() -> None:
    assert S.format_papers_processed(800, 16_000) == "800 (~5.0%)"
    assert S.format_papers_processed(3, 7_000) == "3 (~0.0%)"
    assert S.format_papers_processed(42, None) == "42"
    assert S.format_papers_processed(42, 0) == "42"


def test_build_stats_block_includes_pct_only_with_total() -> None:
    block = S.build_stats_block(10, 7, 3, 800, "2026-12-20 UTC", 16_000)
    assert block.startswith(S.STATS_START) and block.endswith(S.STATS_END)
    assert "| 10 | 7 | 3 | 800 (~5.0%) | 2026-12-20 UTC |" in block
    assert "| 10 | 7 | 3 | 800 | 2026-12-20 UTC |" in S.build_stats_block(10, 7, 3, 800, "2026-12-20 UTC")


def test_pubmed_total_fetches_caches_and_refreshes(tmp_path: Path, monkeypatch) -> None:
    calls: list[str] = []

    def fake_count(query: str, **kw) -> int:
        calls.append(query)
        assert kw == {"tool": "tsc-kb", "email": "jane@example.org"}
        return 7000 + len(calls)

    monkeypatch.setattr(S, "fetch_pubmed_count", fake_count)
    cfg = _cfg()
    d0 = date(2026, 12, 1)
    assert S.pubmed_total(tmp_path, cfg, today=d0) == 7001
    cache = json.loads((tmp_path / "literature" / "pubmed_total.json").read_text())
    assert cache == {"query": S.disease_pubmed_query(cfg), "count": 7001, "fetched": "2026-12-01"}
    # Fresh cache is reused without a request
    assert S.pubmed_total(tmp_path, cfg, today=date(2026, 12, 20)) == 7001
    assert len(calls) == 1
    # Stale cache is refreshed
    assert S.pubmed_total(tmp_path, cfg, today=date(2027, 2, 1)) == 7002
    # A changed query invalidates the cache
    assert S.pubmed_total(tmp_path, _cfg('"TSC"[tiab]'), today=date(2027, 2, 1)) == 7003


def test_pubmed_total_offline_and_failure_fallbacks(tmp_path: Path, monkeypatch) -> None:
    def boom(*_a, **_k):
        raise ConnectionError("NCBI down")

    monkeypatch.setattr(S, "fetch_pubmed_count", boom)
    cfg = _cfg()
    assert S.pubmed_total(tmp_path, cfg) is None
    assert S.pubmed_total(tmp_path, cfg, fetch=False) is None
    cache = tmp_path / "literature" / "pubmed_total.json"
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps({"query": S.disease_pubmed_query(cfg), "count": 5000, "fetched": "2020-01-01"}))
    # Stale cache: fetch fails -> stale count; no fetch -> stale count
    assert S.pubmed_total(tmp_path, cfg) == 5000
    assert S.pubmed_total(tmp_path, cfg, fetch=False) == 5000
    cache.write_text("{not json")
    assert S.pubmed_total(tmp_path, cfg, fetch=False) is None


def test_fetch_pubmed_count_parses_esearch(monkeypatch) -> None:
    import requests

    seen: dict = {}

    class _R:
        def raise_for_status(self) -> None:
            pass

        def json(self) -> dict:
            return {"esearchresult": {"count": "16058"}}

    def fake_get(url, params=None, timeout=None):
        seen.update(url=url, params=params)
        return _R()

    monkeypatch.setattr(requests, "get", fake_get)
    monkeypatch.setenv("NCBI_API_KEY", "k")
    assert S.fetch_pubmed_count("q", tool="t", email="e@x") == 16058
    assert seen["url"] == S.ESEARCH_URL
    assert seen["params"] == {
        "db": "pubmed", "term": "q", "retmax": "0", "retmode": "json", "tool": "t", "email": "e@x", "api_key": "k",
    }


def test_build_graph_stats_block_renders_standalone_table() -> None:
    block = S.build_graph_stats_block(
        {"total_nodes": 25083, "biological_entities": 6517, "total_edges": 93191, "typed_biological_edges": 1028,
         "entity_links": 74688}
    )
    lines = block.splitlines()
    assert lines[0] == S.GRAPH_STATS_START and lines[-1] == S.GRAPH_STATS_END
    assert "Total nodes" in lines[1] and "Entity links" in lines[1]
    assert lines[3] == "| 25083 | 6517 | 93191 | 1028 | 74688 |"


@pytest.fixture(scope="module")
def graph_repo(tmp_path_factory) -> Path:
    return write_graph_repo(tmp_path_factory.mktemp("stats") / "tsc-kb")


def test_compute_graph_stats_matches_plan_and_seeds(graph_repo: Path) -> None:
    plan = make_plan(load_inputs(graph_repo, validate=False))
    g = S.compute_graph_stats(graph_repo)
    n_links = sum(len(c["links"]) for c in plan["claims"])
    assert g["claims"] == len(plan["claims"]) == 20
    assert g["publications"] == len(plan["publications"]) == 5
    assert g["biological_entities"] == len(plan["entities"]) == 17  # seed nodes already appear in claims
    assert g["typed_biological_edges"] == len(plan["edges"]) + 1 == 20  # + the seed PART_OF edge
    assert g["entity_links"] == n_links == 40
    assert g["total_nodes"] == 17 + 20 + 5
    assert g["total_edges"] == 20 + 40 + 20
    assert g["nodes_by_label"]["Claim"] == 20 and g["nodes_by_label"]["Pathway"] == 2
    assert g["edges_by_predicate"]["PART_OF"] == 1 and g["edges_by_predicate"]["TREATS"] == 3
    assert g["names"]["NCBIGene:7249"] == "TSC2" and g["names"]["GO:0031929"] == "TOR signaling"
    seed_edge = next(e for e in g["bio_edges"] if e["predicate"] == "PART_OF")
    assert seed_edge["source"] == "seed" and seed_edge["claim_ids"] == []


def test_update_repo_stats_refreshes_both_blocks(graph_repo: Path, monkeypatch) -> None:
    monkeypatch.setattr(S, "fetch_pubmed_count", lambda *_a, **_k: 2000)
    readme = graph_repo / "README.md"
    text = readme.read_text(encoding="utf-8")
    if S.GRAPH_STATS_START not in text:
        text += f"\n### Graph stats\n\n{S.GRAPH_STATS_START}\nold\n{S.GRAPH_STATS_END}\n"
        readme.write_text(text, encoding="utf-8")
    cfg = _cfg()
    res = S.update_repo_stats(graph_repo, cfg)
    out = readme.read_text(encoding="utf-8")
    assert res["papers"] == 5 and res["pubmed_total"] == 2000 and res["papers_pct_of_pubmed"] == 0.25
    assert "| 20 | 19 | 0 | 5 (~0.2%) |" in out
    assert "| 42 | 17 | 80 | 20 | 40 |" in out
    assert res["graph"]["total_nodes"] == 42 and "bio_edges" not in res["graph"]
    assert (graph_repo / "claims" / "provenance.csv").is_file()

    # Without cfg: plain paper count, graph block still refreshed; dry-run collection does not fetch
    S.update_repo_stats(graph_repo)
    assert "| 20 | 19 | 0 | 5 |" in readme.read_text(encoding="utf-8")
    monkeypatch.setattr(S, "fetch_pubmed_count", lambda *_a, **_k: pytest.fail("network used"))
    assert S.collect_stats(graph_repo, cfg, fetch=False)["pubmed_total"] == 2000  # cached


def test_update_repo_stats_without_graph_block_or_inputs(tmp_path: Path) -> None:
    (tmp_path / "claims" / "accepted").mkdir(parents=True)
    (tmp_path / "README.md").write_text(f"# x\n\n{S.STATS_START}\nold\n{S.STATS_END}\n", encoding="utf-8")
    res = S.update_repo_stats(tmp_path)
    assert "graph" not in res and "pubmed_total" not in res
    (tmp_path / "README.md").write_text("# x\n", encoding="utf-8")
    with pytest.raises(ValueError):
        S.update_repo_stats(tmp_path)
