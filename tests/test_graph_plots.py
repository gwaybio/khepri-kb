"""Offline tests for khepri.core.graph_plots (graph overview figures) and the Pages 3D GIF swap."""
from __future__ import annotations

from pathlib import Path

import pytest
from test_stats_extra import write_graph_repo

from khepri.config import load_config

pytest.importorskip("matplotlib")
pytest.importorskip("networkx")

from khepri.core import graph_plots as GP  # noqa: E402
from khepri.core.pages import build_site  # noqa: E402
from khepri.core.stats import compute_graph_stats  # noqa: E402


@pytest.fixture(scope="module")
def graph_repo(tmp_path_factory) -> Path:
    return write_graph_repo(tmp_path_factory.mktemp("graph") / "tsc-kb")


@pytest.fixture(scope="module")
def gstats(graph_repo: Path) -> dict:
    return compute_graph_stats(graph_repo)


def test_build_bio_network_and_layout_deterministic(gstats: dict) -> None:
    G = GP.build_bio_network(gstats)
    assert len(G) == 17
    assert G.number_of_edges() >= 18
    assert G.nodes["NCBIGene:7249"]["display_name"] == "TSC2"  # seed name
    assert G.nodes["GO:0031929"]["display_name"] == "TOR signaling"
    assert G.nodes["CHEBI:68478"]["label"] == "Drug"
    assert G["CHEBI:68478"]["MONDO:0001734"]["edge_group"] == "therapeutic"
    assert G["CHEBI:68478"]["MONDO:0001734"]["claims"] == 2
    assert G["CHEBI:9168"]["HP:0001250"]["neg_only"] is True

    pos1 = GP.compute_layout(G, seed=42)
    pos2 = GP.compute_layout(G, seed=42)
    assert set(pos1) == set(pos2) == set(G.nodes())
    for k in pos1:
        assert float(pos1[k][0]) == pytest.approx(float(pos2[k][0]))
        assert float(pos1[k][1]) == pytest.approx(float(pos2[k][1]))
    pos3d = GP.compute_layout_3d(G, seed=42)
    assert set(pos3d) == set(G.nodes()) and len(next(iter(pos3d.values()))) == 3


def test_select_example_triples_is_generic_and_overridable(graph_repo: Path, gstats: dict) -> None:
    G = GP.build_bio_network(gstats)
    focus = GP.focus_entity_ids(load_config(graph_repo), gstats)
    assert "MONDO:0001734" in focus  # entity named like the disease
    ex = GP.select_example_triples(gstats, G, max_examples=3, focus_ids=focus)
    preds = [e["predicate"] for e in ex]
    assert preds[0] == "TREATS" and ex[0]["subject"] == "CHEBI:68478" and ex[0]["object"] == "MONDO:0001734"
    assert len(set(preds)) == len(preds) == 3
    assert all(e["polarity"] == "positive" for e in ex)

    preferred = [("NCBIGene:6009", "ENCODES", "UniProtKB:Q15382")]
    ex2 = GP.select_example_triples(gstats, G, max_examples=1, preferred=preferred)
    assert (ex2[0]["subject"], ex2[0]["predicate"]) == ("NCBIGene:6009", "ENCODES")


def test_generate_overview_writes_valid_pngs(graph_repo: Path, tmp_path: Path) -> None:
    hb, cp = tmp_path / "graph_hairball.png", tmp_path / "graph_composition.png"
    res = GP.generate_graph_overview_figures(
        graph_repo, load_config(graph_repo), hairball_output=hb, composition_output=cp, dpi=80
    )
    assert res["hairball"]["network_nodes"] == 17
    assert res["hairball"]["examples"][0].startswith("everolimus --[TREATS]-->")
    assert res["composition"]["typed_biological_edges"] == 20
    assert "gif" not in res
    for out in (hb, cp):
        data = out.read_bytes()
        assert data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) > 5_000


def test_render_hairball_3d_gif_two_label_sets(gstats: dict, tmp_path: Path) -> None:
    gif_out = tmp_path / "graph_hairball_3d.gif"
    res = GP.render_hairball_3d_gif(gstats, gif_out, n_frames=4, fps=8, seed=42, dpi=60)
    data = gif_out.read_bytes()
    assert data[:6] in (b"GIF87a", b"GIF89a") and len(data) > 5_000
    assert res["frames"] == 4
    assert len(res["set1"]) >= 4
    assert set(res["set1"]).isdisjoint(set(res["set2"]))


def test_generate_skips_without_graph_inputs(tmp_path: Path) -> None:
    assert GP.generate_graph_overview_figures(tmp_path) == {"skipped": True, "reason": "no_graph_schemas"}


def test_pages_swaps_in_hairball_gif_and_falls_back(graph_repo: Path, tmp_path: Path) -> None:
    cfg = load_config(graph_repo)
    readme = graph_repo / "README.md"
    text = readme.read_text(encoding="utf-8")
    if "docs/graph_hairball.png" not in text:
        readme.write_text(text + "\n![Biological entity network](docs/graph_hairball.png)\n", encoding="utf-8")
    (graph_repo / "docs").mkdir(exist_ok=True)
    (graph_repo / "docs" / "graph_hairball.png").write_bytes(b"\x89PNG\r\n\x1a\nstub")

    plain = build_site(graph_repo, cfg, output_dir=tmp_path / "plain")
    html = plain.read_text(encoding="utf-8")
    assert 'src="docs/graph_hairball.png"' in html and "graph_hairball_3d.gif" not in html

    gif = tmp_path / "x.gif"
    gif.write_bytes(b"GIF89a-stub")
    swapped = build_site(graph_repo, cfg, output_dir=tmp_path / "gif", hairball_gif=gif)
    html2 = swapped.read_text(encoding="utf-8")
    assert 'src="docs/graph_hairball_3d.gif"' in html2 and 'src="docs/graph_hairball.png"' not in html2
    assert (tmp_path / "gif" / "docs" / "graph_hairball_3d.gif").read_bytes() == b"GIF89a-stub"

    missing = build_site(graph_repo, cfg, output_dir=tmp_path / "missing", hairball_gif=tmp_path / "nope.gif")
    assert 'src="docs/graph_hairball.png"' in missing.read_text(encoding="utf-8")

    rendered = build_site(graph_repo, cfg, output_dir=tmp_path / "rendered", render_hairball_gif=True, hairball_gif_frames=2)
    assert 'src="docs/graph_hairball_3d.gif"' in rendered.read_text(encoding="utf-8")
    assert (tmp_path / "rendered" / "docs" / "graph_hairball_3d.gif").read_bytes()[:6] in (b"GIF87a", b"GIF89a")
    assert not (graph_repo / "docs" / "graph_hairball_3d.gif").exists()
