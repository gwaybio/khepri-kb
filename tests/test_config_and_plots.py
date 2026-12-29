"""Unit tests for KhepriConfig, stats aggregation, scope classification, and literature plots."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from khepri.config import (
    DEFAULT_ROLES,
    DiseaseConfig,
    KhepriConfig,
    ProjectConfig,
    ScopeDriftConfig,
    TimelineMilestone,
    load_config,
    save_config,
)
from khepri.core.plots import (
    classify_paper_scope,
    generate_all_literature_plots,
)
from khepri.core.stats import collect_stats, update_readme_stats


def _sample_config() -> KhepriConfig:
    return KhepriConfig(
        project=ProjectConfig(
            slug="tsc-kb",
            github_repo="example-org/tsc-kb",
            pi_name="Jane Doe",
            pi_email="jane@example.org",
            pi_github="@janedoe",
        ),
        disease=DiseaseConfig(
            name="Tuberous Sclerosis Complex",
            short_name="TSC",
            mondo_id="MONDO:0001734",
            omim_id="OMIM:191100",
            core_genes=["TSC1", "TSC2"],
            milestones=[
                TimelineMilestone(1993, "TSC2 cloned"),
                TimelineMilestone(1997, "TSC1 cloned"),
                TimelineMilestone(2010, "Everolimus FDA approval"),
            ],
            scope_drift=ScopeDriftConfig(
                core_mesh=["tuberous sclerosis", "tuberous sclerosis complex 1 protein"],
                core_keywords=["TSC1", "TSC2", "hamartin", "tuberin", "tuberous sclerosis"],
                overlap_terms=["mTOR", "mTORC1", "angiomyolipoma"],
            ),
        ),
    )


def test_default_generic_roles_and_yaml_roundtrip(tmp_path: Path) -> None:
    cfg = _sample_config()
    assert cfg.project.pi_github == "janedoe"
    assert cfg.project.bot_domain == "tsc-kb.bot"
    assert len(cfg.ordered_agents()) == len(DEFAULT_ROLES) == 10
    assert cfg.agent("extractor").handle == "extractor"
    assert cfg.agent("curator").name == "Curator"

    yaml_path = tmp_path / "khepri.yaml"
    save_config(cfg, yaml_path)
    loaded = load_config(tmp_path)
    assert loaded.project.slug == "tsc-kb"
    assert loaded.disease.core_genes == ["TSC1", "TSC2"]
    assert len(loaded.disease.milestones) == 3
    assert loaded.coauthor_trailer == "Co-authored-by: Jane Doe <jane@example.org>"


def test_custom_agent_renaming_shorthand_and_dict() -> None:
    raw = _sample_config().to_dict()
    raw["agents"]["extractor"] = "Scout"
    raw["agents"]["curator"] = {"name": "Lead Curator", "handle": "lead-cur", "tag": "LEAD"}
    cfg = KhepriConfig.from_dict(raw)

    assert cfg.agent("extractor").name == "Scout"
    assert cfg.agent("extractor").handle == "scout"
    assert cfg.agent("extractor").tag == "SCOUT"
    assert cfg.agent("curator").name == "Lead Curator"
    assert cfg.agent("curator").handle == "lead-cur"
    assert cfg.agent("curator").tag == "LEAD"
    # Unmodified roles retain generic defaults
    assert cfg.agent("grounder").handle == "grounder"


def test_stats_unique_triples_and_readme_update(tmp_path: Path) -> None:
    for folder in ("accepted", "pending", "rejected"):
        (tmp_path / "claims" / folder).mkdir(parents=True)
    (tmp_path / "literature").mkdir()
    (tmp_path / "literature" / "processed.md").write_text(
        "| Paper | PMID | Claims | Date | IDs |\n"
        "|---|---|---|---|---|\n"
        "| Smith 1993 | 8269512 | 2 | 2026-01-01 | C0001, C0002 |\n"
        "| Jones 2010 | 20592201 | 1 | 2026-01-02 | C0003 |\n",
        encoding="utf-8",
    )

    # Two accepted claims sharing the SAME positive triple, one with negative polarity, one claim-only
    c1 = {
        "claim_id": "C0001",
        "status": "accepted",
        "source_pmid": "PMID:8269512",
        "semantic_triple": {
            "subject_id": "UniProtKB:P49815",
            "predicate": "INHIBITS",
            "object_id": "REACT:R-HSA-165159",
        },
    }
    c2 = {
        "claim_id": "C0002",
        "status": "accepted",
        "source_pmid": "PMID:8269512",
        "semantic_triple": {
            "subject_id": "UniProtKB:P49815",
            "predicate": "INHIBITS",
            "object_id": "REACT:R-HSA-165159",
            "result_polarity": "positive",
        },
    }
    c3 = {
        "claim_id": "C0003",
        "status": "accepted",
        "source_pmid": "PMID:20592201",
        "semantic_triple": {
            "subject_id": "UniProtKB:P49815",
            "predicate": "INHIBITS",
            "object_id": "REACT:R-HSA-165159",
            "result_polarity": "negative",
        },
    }
    c4 = {"claim_id": "C0004", "status": "accepted", "source_pmid": "PMID:20592201", "semantic_triple": None}
    for name, obj in (("C0001", c1), ("C0002", c2), ("C0003", c3), ("C0004", c4)):
        (tmp_path / "claims" / "accepted" / f"{name}.json").write_text(json.dumps(obj), encoding="utf-8")

    (tmp_path / "README.md").write_text(
        "# tsc-kb\n\n<!-- STATS_START -->\nold\n<!-- STATS_END -->\n",
        encoding="utf-8",
    )
    stats = update_readme_stats(tmp_path)
    assert stats["accepted"] == 4
    assert stats["unique_triples"] == 2
    assert stats["papers"] == 2
    readme = (tmp_path / "README.md").read_text(encoding="utf-8")
    assert "| 4 | 2 | 0 | 2 |" in readme


def test_scope_drift_classification() -> None:
    sd = _sample_config().disease.scope_drift
    cat, _ = classify_paper_scope(
        title="Identification of the TSC2 tumor suppressor gene", scope_cfg=sd
    )
    assert cat == "core_disease"
    cat2, _ = classify_paper_scope(
        title="Hyperactive mTORC1 signaling in renal lesions", scope_cfg=sd
    )
    assert cat2 == "broad_pathway_or_model"
    cat3, _ = classify_paper_scope(
        title="Novel catalytic mechanism of bacterial DNA gyrase", scope_cfg=sd
    )
    assert cat3 == "flagged_drift"


def test_literature_plots_generation(tmp_path: Path) -> None:
    pytest.importorskip("matplotlib")
    cfg = _sample_config()
    (tmp_path / "claims" / "accepted").mkdir(parents=True)
    (tmp_path / "literature").mkdir()
    (tmp_path / "literature" / "processed.md").write_text(
        "| Paper | PMID | Claims | Date | IDs |\n"
        "|---|---|---|---|---|\n"
        "| European Consortium 1993 (Cell) | 8269512 | 1 | 2026-01-01 | C0001 |\n"
        "| van Slegtenhorst et al. 1997 (Science) | 9242607 | 1 | 2026-01-01 | C0002 |\n"
        "| Krueger et al. 2010 (NEJM) | 21047224 | 1 | 2026-01-01 | C0003 |\n",
        encoding="utf-8",
    )
    (tmp_path / "literature" / "paper_access.csv").write_text(
        "pmid,access_status,pmcid\n"
        "8269512,paywalled,\n"
        "9242607,paywalled,\n"
        "21047224,open_access,PMC3001234\n",
        encoding="utf-8",
    )
    (tmp_path / "literature" / "paper_fields.csv").write_text(
        "pmid,icite_domain,openalex_field,openalex_subfield\n"
        "8269512,Molecular / Cellular,Biochemistry,Genetics\n"
        "9242607,Molecular / Cellular,Biochemistry,Genetics\n"
        "21047224,Human / Clinical,Medicine,Neurology\n",
        encoding="utf-8",
    )
    for idx, (pmid, sdate) in enumerate(
        [("8269512", "1993-12-31"), ("9242607", "1997-08-08"), ("21047224", "2010-11-04")],
        start=1,
    ):
        (tmp_path / "claims" / "accepted" / f"C000{idx}.json").write_text(
            json.dumps({"claim_id": f"C000{idx}", "source_pmid": f"PMID:{pmid}", "source_date": sdate}),
            encoding="utf-8",
        )

    summary = generate_all_literature_plots(tmp_path, cfg, fetch_missing=False)
    assert summary["cdf"]["total_papers"] == 3
    assert summary["access"]["open_access_papers"] == 1
    for fname in (
        "papers_by_year_cdf.png",
        "papers_by_field_cdf.png",
        "papers_by_access_stacked.png",
    ):
        p = tmp_path / "literature" / fname
        assert p.is_file() and p.stat().st_size > 10_000
