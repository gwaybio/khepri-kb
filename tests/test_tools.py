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
    assert res["remaining_eligible"] == 0
    assert res["rate_limited"] is False
    assert closed[0][1].startswith("[Graph Builder] STATUS: CLOSED") and "@" not in closed[0][1]


def test_close_graphed_issues_max_close_and_rate_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _init(tmp_path / "r")
    for idx, pmid in enumerate(("1111111", "2222222", "3333333"), 1):
        (repo / "claims" / "accepted" / f"C000{idx}.json").write_text(json.dumps({"source_pmid": f"PMID:{pmid}"}))
    open_issues = [
        {"number": 10, "title": "[EXTRACTOR] Read: A — PMID:1111111 — OA"},
        {"number": 11, "title": "[EXTRACTOR] Read: B — PMID:2222222 — OA"},
        {"number": 12, "title": "[EXTRACTOR] Read: C — PMID:3333333 — OA"},
    ]
    closed: list[int] = []
    monkeypatch.setattr("khepri.core.issues.close_issue", lambda n, c, root: closed.append(n))
    res = close_graphed_issues(repo, load_config(repo), apply=True, commit_sha="abc1234", open_issues=open_issues, max_close=2)
    assert res["eligible"] == 3
    assert res["closed_issues"] == [10, 11]
    assert res["remaining_eligible"] == 1
    assert res["rate_limited"] is False

    def _boom(n: int, c: str, root: Path) -> None:
        if n == 11:
            raise RuntimeError("HTTP 403: You have exceeded a secondary rate limit")
        closed.append(n)

    closed.clear()
    monkeypatch.setattr("khepri.core.issues.close_issue", _boom)
    res2 = close_graphed_issues(repo, load_config(repo), apply=True, commit_sha="abc1234", open_issues=open_issues)
    assert res2["closed_issues"] == [10]
    assert res2["rate_limited"] is True
    assert res2["remaining_eligible"] == 2
    assert len(res2["errors"]) == 1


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



def test_both_backends_render_both_sections_and_build_dispatch(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = tmp_path / "both"
    assert khepri_main([
        "init", str(repo), "--slug", "both-kb", "--disease", "Example Disease", "--short-name", "ED",
        "--repo", "o/both-kb", "--pi-name", "Jane Doe", "--pi-email", "j@x.org", "--pi-github", "jd",
        "--graph-backend", "both",
    ]) == 0
    cfg = load_config(repo)
    assert cfg.project.graph_backends == ["neo4j", "ladybug"]
    agents = (repo / "AGENTS.md").read_text()
    assert "## Graph databases: Neo4j and LadybugDB" in agents
    assert "### Neo4j" in agents and "### LadybugDB" in agents and "NEO4J_PASSWORD" in agents
    skill = next((repo / ".hermes/agentic_harness/skills/role_skills/graph-builder").glob("*/SKILL.md")).read_text()
    assert "Running the builder (Neo4j)" in skill and "Running the builder (LadybugDB)" in skill
    assert harness_problems(repo, cfg) == []
    capsys.readouterr()
    # --backend must name a configured backend; schema flags need neo4j
    assert khepri_main(["build-graph", "--repo-root", str(repo), "--backend", "ladybug", "--schema-only"]) == 2
    one = tmp_path / "one"
    assert khepri_main([
        "init", str(one), "--slug", "one-kb", "--disease", "Example Disease", "--short-name", "ED",
        "--repo", "o/one-kb", "--pi-name", "Jane Doe", "--pi-email", "j@x.org", "--pi-github", "jd",
        "--graph-backend", "ladybug",
    ]) == 0
    assert khepri_main(["build-graph", "--repo-root", str(one), "--backend", "neo4j"]) == 2
    assert "not configured" in capsys.readouterr().err


def test_refresh_blocks_on_edited_khepri_files_and_force_backs_them_up(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = _init(tmp_path / "r")
    assert (repo / ".khepri/manifest.json").is_file()
    ci = repo / ".github/workflows/ci.yml"
    original = ci.read_text()
    ci.write_text(original + "# local tweak\n")
    capsys.readouterr()
    assert khepri_main(["init", str(repo), "--refresh"]) == 1
    out = capsys.readouterr()
    assert "BLOCKED: .github/workflows/ci.yml is khepri-owned" in out.out
    assert ci.read_text().endswith("# local tweak\n")  # nothing written
    assert khepri_main(["init", str(repo), "--refresh", "--force"]) == 0
    assert ci.read_text() == original
    backups = list((repo / ".khepri/backup").rglob("ci.yml"))
    assert backups and backups[0].read_text().endswith("# local tweak\n")


def test_refresh_updates_unedited_pi_files_keeps_edited_ones_and_removes_orphans(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import json as _json

    repo = _init(tmp_path / "r")
    mpath = repo / ".khepri/manifest.json"
    manifest = _json.loads(mpath.read_text())
    # Simulate an older template: the PI never touched METHODS.md, but khepri's template changed since.
    methods = repo / "METHODS.md"
    methods.write_text("old template\n")
    from khepri.upgrade import sha256

    manifest["files"]["METHODS.md"]["sha256"] = sha256(b"old template\n")
    # The PI edited the edge constraints; khepri's template differs from the edit.
    gov = repo / "scientific-governance/scientific-claim-rules/edge_constraints.yaml"
    gov.write_text(gov.read_text() + "\n# PI edit\n")
    # A file an older khepri generated but no longer does.
    orphan = repo / ".github/workflows/retired.yml"
    orphan.write_text("name: retired\n")
    manifest["files"][".github/workflows/retired.yml"] = {"owner": "khepri", "sha256": sha256(b"name: retired\n")}
    mpath.write_text(_json.dumps(manifest))

    capsys.readouterr()
    assert khepri_main(["init", str(repo), "--refresh", "--dry-run"]) == 0
    dry = capsys.readouterr().out
    assert "update (never edited): 1" in dry and "drift (kept): 1" in dry and "remove (no longer generated): 1" in dry
    assert methods.read_text() == "old template\n" and orphan.exists()  # dry run wrote nothing

    assert khepri_main(["init", str(repo), "--refresh", "--propose"]) == 0
    assert methods.read_text() != "old template\n"
    assert gov.read_text().endswith("# PI edit\n")
    assert (repo / ".khepri/proposed/scientific-governance/scientific-claim-rules/edge_constraints.yaml").is_file()
    assert not orphan.exists()


def test_refresh_of_a_pre_manifest_repo_migrates_layout_and_warns(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = _init(tmp_path / "r")
    (repo / ".khepri/manifest.json").unlink()
    (repo / "knowledge-graph").rename(repo / "knowledge_graph")
    (repo / "swarm_memory").mkdir()
    (repo / "swarm_memory/claim_pipeline_runs_log.jsonl").write_text('{"run": 1}\n')
    stale_skill = repo / ".hermes/agentic_harness/skills/role_skills/curator/old-skill-name/SKILL.md"
    stale_skill.parent.mkdir(parents=True)
    stale_skill.write_text("old\n")
    capsys.readouterr()
    assert khepri_main(["init", str(repo), "--refresh"]) == 0
    out = capsys.readouterr().out
    assert "No .khepri/manifest.json" in out and "knowledge_graph/ -> knowledge-graph/" in out
    assert (repo / "knowledge-graph/seeds/entity_names.csv").is_file() and not (repo / "knowledge_graph").exists()
    assert (repo / "logs/claim_pipeline_runs_log.jsonl").read_text() == '{"run": 1}\n'
    assert not (repo / "swarm_memory").exists() and not stale_skill.exists()
    assert (repo / ".khepri/manifest.json").is_file()


def test_build_graph_defaults_to_ladybug_including_legacy_configs(tmp_path: Path) -> None:
    import yaml

    repo = _init(tmp_path / "r")
    raw = yaml.safe_load((repo / "khepri.yaml").read_text())
    raw["project"]["graph_backend"] = "both"
    (repo / "khepri.yaml").write_text(yaml.safe_dump(raw))
    assert load_config(repo).project.default_build_backend == "ladybug"
    raw["project"].pop("graph_backend")
    (repo / "khepri.yaml").write_text(yaml.safe_dump(raw))
    legacy = load_config(repo).project
    assert legacy.graph_backends == ["ladybug"] and not legacy.graph_backend_explicit



def test_refresh_interactive_decisions_show_diff_and_back_up(tmp_path: Path) -> None:
    from khepri.config import load_config as _load
    from khepri.scaffold import plan_refresh, scaffold_repo
    from khepri.upgrade import resolve_interactively

    repo = _init(tmp_path / "r")
    ci = repo / ".github/workflows/ci.yml"
    ci.write_text(ci.read_text() + "# local tweak\n")
    readme = repo / "README.md"
    readme.write_text(readme.read_text() + "\nPI notes\n")
    cfg = _load(repo)
    plan = plan_refresh(cfg, repo)
    assert plan.blockers and set(plan.decisions) == {".github/workflows/ci.yml", "README.md"}
    answers = iter(["d", "y", "n"])  # ci.yml (edited khepri-owned, asked first): diff, then overwrite; README: keep
    shown: list[str] = []
    assert resolve_interactively(plan, lambda _prompt: next(answers), shown.append)
    assert any("(khepri template)" in s and "-# local tweak" in s for s in shown)
    assert not plan.blockers
    scaffold_repo(cfg, repo, refresh=True, plan=plan)
    assert not ci.read_text().endswith("# local tweak\n")
    assert next((repo / ".khepri/backup").rglob("ci.yml")).read_text().endswith("# local tweak\n")
    assert readme.read_text().endswith("PI notes\n")
    # quitting aborts without deciding
    ci.write_text(ci.read_text() + "# again\n")
    plan = plan_refresh(cfg, repo)
    assert not resolve_interactively(plan, lambda _p: "q", lambda _t: None)



def test_stats_and_plots_survive_an_invalid_graph_plan(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from khepri.core.stats import collect_stats

    repo = _init(tmp_path / "r")
    bad = {"claim_id": "C0001", "status": "accepted", "related_nodes": [{"label": "Gene", "identifier": "NCBIGene:1"}],
           "source_pmid": "PMID:1", "curation_history": []}
    (repo / "claims/accepted/C0001.json").write_text(json.dumps(bad))
    stats = collect_stats(repo, load_config(repo), fetch=False)
    assert stats["accepted"] == 1 and "graph" not in stats and "problem" in stats["graph_error"]
    assert "graph stats skipped" in capsys.readouterr().err



def test_orchestrator_harness_changes_agent_skill_is_generated(tmp_path: Path) -> None:
    from khepri.scaffold import generated_outputs

    repo = _init(tmp_path / "r")
    cfg = load_config(repo)
    h, slug = cfg.agent("orchestrator").handle, cfg.project.slug
    d = repo / ".hermes/agentic_harness/skills/agent_skills" / h / f"{slug}-harness-changes"
    skill = (d / "SKILL.md").read_text()
    assert f"name: {slug}-harness-changes" in skill and "{{" not in skill
    assert (d / "references/behavior-check.md").is_file() and (d / "references/review-comment-triage.md").is_file()
    owned = {o.rel: o for o in generated_outputs(cfg)}
    assert str((d / "SKILL.md").relative_to(repo)) in owned
