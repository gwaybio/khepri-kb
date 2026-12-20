"""Offline tests for the ported grounding/queue tools: variants, identifiers, issue auto-close, harness checks."""
from __future__ import annotations

import json
import urllib.parse
from collections import Counter
from datetime import date
from pathlib import Path

import pytest

from khepri.cli import main as khepri_main
from khepri.config import load_config
from khepri.core import identifiers as il
from khepri.core import variants as vn
from khepri.core.harness_checks import harness_problems
from khepri.core.issues import close_graphed_issues, select_closable_issues

FIX = Path(__file__).parent / "fixtures"
TODAY = date(2026, 12, 20)


def _init(target: Path) -> Path:
    assert khepri_main([
        "init", str(target), "--slug", "tsc-kb", "--disease", "Tuberous Sclerosis Complex",
        "--short-name", "TSC", "--repo", "example-org/tsc-kb", "--pi-name", "Jane Doe",
        "--pi-email", "jane@example.org", "--pi-github", "janedoe",
    ]) == 0
    return target


# --- variants (recorded VariantValidator answers for BRCA1) --------------------------------------

def _recorded(desc: str) -> dict:
    return json.loads((FIX / f"vv_{desc.replace(':', '_').replace('.', '_').replace('>', '_')}.json").read_text())


def _fake(*descs: str):
    table = {d: _recorded(d) for d in descs}
    asked: list[str] = []

    def fetch(url: str):
        desc = urllib.parse.unquote(url.split("/GRCh38/")[1].split("/mane_select")[0])
        asked.append(desc)
        if desc not in table:
            raise AssertionError(f"unexpected request {desc}")
        return table[desc]

    return fetch, asked


def test_variant_on_mane_transcript_is_normalized_in_one_request() -> None:
    f, asked = _fake("NM_007294.4:c.68_69del")
    out = vn.normalize("c.68_69del", "NM_007294.4", f, TODAY)
    assert out["genomic_hgvs"] == "NC_000017.11:g.43124030_43124031del"
    assert out["mane_c_hgvs"] == "NM_007294.4:c.68_69del"
    assert out["mane_p_hgvs"] == "NP_009225.1:p.(Glu23ValfsTer17)"
    assert out["tool"] == "VariantValidator" and out["normalized_date"] == "2026-12-20"
    assert asked == ["NM_007294.4:c.68_69del"]


def test_older_transcript_is_projected_through_the_genome_to_mane() -> None:
    f, asked = _fake("NM_007300.4:c.68_69del", "NC_000017.11:g.43124030_43124031del")
    out = vn.normalize("NM_007300.4:c.68_69del", "not stated", f, TODAY)
    assert out["mane_c_hgvs"] == "NM_007294.4:c.68_69del"
    assert asked == ["NM_007300.4:c.68_69del", "NC_000017.11:g.43124030_43124031del"]


@pytest.mark.parametrize("text, ref, msg", [
    ("c.68_69del", "not stated", "no reference sequence"),
    ("c.68_69del", "", "no reference sequence"),
    ("c.68_69del", "BRCA1", "not a RefSeq accession"),
    ("chr17:g.1A>G", "", "not a RefSeq accession"),
    ("NP_009225.1:p.Glu23fs", "", "protein-level"),
])
def test_variants_that_cannot_be_normalized_make_no_request(text: str, ref: str, msg: str) -> None:
    def never(url: str):
        raise AssertionError("a request was made")

    with pytest.raises(vn.CannotNormalize, match=msg):
        vn.normalize(text, ref, never, TODAY)


def test_variant_gene_guard_and_object_shape() -> None:
    with pytest.raises(vn.CannotNormalize, match="not TP53"):
        vn.normalize("NM_007294.4:c.68_69del", "", _fake("NM_007294.4:c.68_69del")[0], TODAY, gene="TP53")
    obj = vn.normalize_variant_object(
        {"text": "c.68_69del", "reference_sequence": "NM_007294.4"}, _fake("NM_007294.4:c.68_69del")[0], TODAY
    )
    assert obj["text"] == "c.68_69del" and obj["reference_sequence"] == "NM_007294.4"


def test_variant_cli_exit_codes(capsys: pytest.CaptureFixture[str]) -> None:
    assert vn.main(["--text", "c.68_69del", "--reference", "NM_007294.4"], fetch=_fake("NM_007294.4:c.68_69del")[0]) == 0
    assert "NP_009225.1" in capsys.readouterr().out
    assert vn.main(["--text", "c.68_69del"]) == 1

    def boom(url: str):
        raise vn.CannotRun("URLError: no network")

    assert vn.main(["--text", "NM_007294.4:c.68_69del"], fetch=boom) == 2


# --- identifiers ----------------------------------------------------------------------------------

def _ols(obo_id: str, label: str, obsolete: bool = False) -> dict:
    return {"_embedded": {"terms": [{"obo_id": obo_id, "label": label, "is_obsolete": obsolete}]}}


LABELS = {"ECO:0000178": "in vivo assay evidence", "ECO:0000180": "clinical study evidence"}


def _answer(url: str):
    if "esummary" in url:
        key = url.rsplit("id=", 1)[1]
        if key == "9606":
            return {"result": {key: {"uid": key, "taxid": 9606, "scientificname": "Homo sapiens"}}}
        return {"result": {key: {"uid": key, "error": "cannot get document summary"}}}
    if "cellosaurus" in url:
        if "CVCL_0030" not in url:
            raise il.NotFound("HTTP 404")
        return {"Cellosaurus": {"cell-line-list": [{"accession-list": [{"value": "CVCL_0030"}],
                                                     "name-list": [{"type": "identifier", "value": "HeLa"}]}]}}
    if "alliancegenome" in url:
        if "MGI:1857712" not in url:
            raise il.NotFound("HTTP 400")
        return {"allele": {"primaryExternalId": "MGI:1857712", "alleleSymbol": {"formatText": "Nr5a1<tm1Enl>"}}}
    if "/cl/" in url and "CL_0000540" in url:
        return _ols("CL:0000540", "neuron")
    if "/uberon/" in url and "UBERON_0000955" in url:
        return _ols("UBERON:0000955", "brain")
    if "/eco/" in url:
        key = "ECO:" + url.split("%2FECO_")[1]
        if key in LABELS:
            return _ols(key, LABELS[key])
        if key == "ECO:9999998":
            return _ols(key, "old term", obsolete=True)
    return {"_embedded": {"terms": []}}


@pytest.mark.parametrize("field, ident, label", [
    ("organism_id", "NCBITaxon:9606", "Homo sapiens"), ("cell_line_id", "CVCL_0030", "HeLa"),
    ("cell_type_id", "CL:0000540", "neuron"), ("tissue_id", "UBERON:0000955", "brain"),
    ("genotype_id", "MGI:1857712", "Nr5a1<tm1Enl>"), ("evidence_type", "ECO:0000178", "in vivo assay evidence"),
])
def test_identifier_resolves_to_label(field: str, ident: str, label: str) -> None:
    assert il.lookup(field, ident, _answer) == label


@pytest.mark.parametrize("field, ident", [
    ("organism_id", "NCBITaxon:123"), ("cell_line_id", "CVCL_NOPE"), ("cell_type_id", "CL:9999999"),
    ("genotype_id", "MGI:1"), ("evidence_type", "ECO:9999998"),
])
def test_unknown_or_obsolete_identifier_is_not_found(field: str, ident: str) -> None:
    with pytest.raises(il.NotFound):
        il.lookup(field, ident, _answer)


def test_malformed_identifier_refused_before_any_request() -> None:
    def never(url: str):
        raise AssertionError("a request was made")

    for field, bad in [("organism_id", "9606"), ("cell_type_id", "UBERON:1"), ("evidence_type", "clinical")]:
        with pytest.raises(ValueError):
            il.lookup(field, bad, never)


def test_claim_check_reports_problems_and_eco_label_mismatch() -> None:
    found, problems = il.check_claim(
        {"organism_id": "NCBITaxon:123", "tissue_id": "UBERON:0000955", "evidence_type": "ECO:0000180"},
        _answer, {"ECO:0000180": "clinical study"},
    )
    assert [f for f, _, _ in found] == ["tissue_id", "evidence_type"]
    assert len(problems) == 2 and any("clinical study evidence" in p for p in problems)


def test_scaffolded_contract_labels_are_used_by_default(tmp_path: Path) -> None:
    repo = _init(tmp_path / "r")
    assert il.contract_labels(repo)["ECO:0000178"] == "in vivo assay evidence"
    found, problems = il.check_claim({"evidence_type": "ECO:0000178"}, _answer, repo_root=repo)
    assert problems == [] and found


# --- issue auto-close -----------------------------------------------------------------------------

def test_select_closable_issues_uses_extractor_tag_and_pending_guard() -> None:
    issues = [
        {"number": 3, "title": "[EXTRACTOR] Read: A (2020) — J — PMID:1234567 — OA"},
        {"number": 4, "title": "[EXTRACTOR] Read: B (2021) — J — PMID:2345678 — OA"},
        {"number": 5, "title": "[CURATOR] PMID:1234567 schema question"},
        {"number": 6, "title": "[EXTRACTOR] Read: C — PMID:3456789"},
    ]
    accepted = Counter({"1234567": 2, "2345678": 1})
    out = select_closable_issues(issues, accepted, {"2345678"}, tag="EXTRACTOR")
    assert [i["number"] for i in out] == [3]
    assert select_closable_issues(issues, accepted, set(), tag="EXTRACTOR", built_pmids={"2345678"})[0]["number"] == 4


def test_close_graphed_issues_comments_as_graph_builder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _init(tmp_path / "r")
    (repo / "claims" / "accepted" / "C0001.json").write_text(json.dumps({"source_pmid": "PMID:1234567"}))
    closed: list[tuple[int, str]] = []
    monkeypatch.setattr("khepri.core.issues.close_issue", lambda n, c, root: closed.append((n, c)))
    res = close_graphed_issues(
        repo, load_config(repo), apply=True, commit_sha="abc1234",
        open_issues=[{"number": 7, "title": "[EXTRACTOR] Read: X — PMID:1234567 — OA"}],
    )
    assert res["closed_issues"] == [7]
    assert closed[0][1].startswith("[Graph Builder] STATUS: CLOSED") and "@" not in closed[0][1]


# --- harness checks -------------------------------------------------------------------------------

def test_fresh_scaffold_has_no_harness_problems_and_drift_is_caught(tmp_path: Path) -> None:
    repo = _init(tmp_path / "r")
    cfg = load_config(repo)
    assert harness_problems(repo, cfg) == []
    (repo / ".hermes" / "profiles" / "curator" / "gitconfig").write_text("[user]\n    name = Someone\n")
    (repo / ".hermes" / "profiles" / "grounder" / "config.yaml").write_text("api_key: abcdefghijklmnopqrstu\n")
    skill = next((repo / ".hermes/agentic_harness/skills/role_skills/extractor").glob("*/SKILL.md"))
    skill.write_text(skill.read_text() + "\nSee `scripts/does_not_exist.py`.\n")
    problems = harness_problems(repo, cfg)
    assert any("curator: gitconfig identity" in p for p in problems)
    assert any("looks like a secret" in p for p in problems)
    assert any("scripts/does_not_exist.py" in p for p in problems)
    assert khepri_main(["doctor", "--repo-root", str(repo)]) == 1


def test_new_cli_commands_are_registered() -> None:
    from khepri.cli import build_parser

    sub = next(a for a in build_parser()._actions if a.dest == "command")
    for name in ("verify-paper", "lookup-ids", "normalize-variant", "close-graphed-issues"):
        assert name in sub.choices  # type: ignore[union-attr]


# --- local claim-ID counter and graph backend ----------------------------------------------------

def _pending(repo: Path, pid: str, **extra) -> None:
    claim = {"pending_id": pid, "claim_id": None, "status": "pending",
             "curation_history": [{"event": "extracted", "date": "2026-01-01", "agent": "extractor"}], **extra}
    (repo / "claims" / "pending" / f"pending_{pid}.json").write_text(json.dumps(claim))


def test_accept_reject_resurrect_use_a_local_counter_floored_to_existing_ids(tmp_path: Path) -> None:
    from khepri.core.ids import accept_claim, counter_paths, reject_claim, resurrect_claim

    repo = _init(tmp_path / "r")
    (repo / "claims" / "accepted" / "C0041.json").write_text("{}")
    for pid in ("0000aaaa", "0000bbbb", "0000cccc"):
        _pending(repo, pid)
    assert accept_claim("0000aaaa", repo_root=repo, curation_date="2026-02-02") == "C0042"
    assert accept_claim("0000bbbb", repo_root=repo) == "C0043"
    rid = reject_claim("0000cccc", rejection_class="structural", reason="bad predicate", repo_root=repo)
    assert rid == "R0001"
    assert counter_paths(repo)[0].is_file()
    new_pid = resurrect_claim("R0001", reason="PMID:1234567 supports it", repo_root=repo)
    revived = json.loads((repo / "claims" / "pending" / f"pending_{new_pid}.json").read_text())
    assert revived["resurrected_from"] == "R0001" and revived["status"] == "pending"
    assert not (repo / "claims" / "rejected" / "R0001.json").exists()
    # the stored counter never goes backwards, even when files disappear
    (repo / "claims" / "accepted" / "C0043.json").unlink()
    _pending(repo, "0000dddd")
    assert accept_claim("0000dddd", repo_root=repo) == "C0044"


def test_secondary_claims_are_never_accepted_and_the_counter_does_not_move(tmp_path: Path) -> None:
    from khepri.core.ids import accept_claim

    repo = _init(tmp_path / "r")
    (repo / "claims" / "secondary" / "pending_0000eeee.json").write_text(json.dumps(
        {"pending_id": "0000eeee", "claim_id": None, "status": "pending", "source_tier": "secondary"}))
    with pytest.raises(ValueError, match="secondary"):
        accept_claim("0000eeee", repo_root=repo)
    assert (repo / "claims" / "secondary" / "pending_0000eeee.json").is_file()
    _pending(repo, "0000ffff")
    assert accept_claim("0000ffff", repo_root=repo) == "C0001"


def test_ids_cli_accepts_and_rejects(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = _init(tmp_path / "r")
    _pending(repo, "0000abcd")
    _pending(repo, "0000dcba")
    capsys.readouterr()
    assert khepri_main(["ids", "accept", "0000abcd", "--by", "curator", "--repo-root", str(repo)]) == 0
    assert khepri_main(["ids", "reject", "0000dcba", "--class", "biological", "--reason", "x",
                        "--repo-root", str(repo)]) == 0
    out = capsys.readouterr().out.split()
    assert out == ["C0001", "R0001"]
    assert khepri_main(["ids", "reject", "0000dcba", "--repo-root", str(repo)]) == 2


def test_ladybug_backend_config_renders_backend_specific_harness(tmp_path: Path) -> None:
    repo = tmp_path / "lb"
    assert khepri_main([
        "init", str(repo), "--slug", "lb-kb", "--disease", "Example Disease", "--short-name", "ED",
        "--repo", "o/lb-kb", "--pi-name", "Jane Doe", "--pi-email", "j@x.org", "--pi-github", "jd",
        "--graph-backend", "ladybug",
    ]) == 0
    cfg = load_config(repo)
    assert cfg.project.graph_backend == "ladybug"
    agents = (repo / "AGENTS.md").read_text()
    assert "## Graph database: LadybugDB" in agents and "knowledge-graph/lb-kb.lbug" in agents
    assert "NEO4J_PASSWORD" not in agents
    skill = next((repo / ".hermes/agentic_harness/skills/role_skills/graph-builder").glob("*/SKILL.md")).read_text()
    assert "Running the builder (LadybugDB)" in skill and "KHEPRI_BUILD_LIVE" not in skill
    assert 'khepri-kb[ladybug] @ git+' in (repo / "pyproject.toml").read_text()
    assert "*.lbug" in (repo / ".gitignore").read_text()
    assert harness_problems(repo, cfg) == []
    with pytest.raises(ValueError, match="graph_backend"):
        import yaml
        raw = yaml.safe_load((repo / "khepri.yaml").read_text())
        raw["project"]["graph_backend"] = "sqlite"
        (repo / "khepri.yaml").write_text(yaml.safe_dump(raw))
        load_config(repo)
