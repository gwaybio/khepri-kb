"""Offline tests for khepri.core.scope_drift (PubMed-MeSH scope drift health check)."""
from __future__ import annotations

import importlib.util
import io
import json
import tarfile
from pathlib import Path

import pytest

from khepri.config import (
    DiseaseConfig,
    KhepriConfig,
    ProjectConfig,
    ScopeDriftConfig,
)
from khepri.core import plots as P
from khepri.core import scope_drift as sd

HAS_MPL = importlib.util.find_spec("matplotlib") is not None


def _cfg() -> KhepriConfig:
    return KhepriConfig(
        project=ProjectConfig(
            slug="tsc-kb", github_repo="example-org/tsc-kb", pi_name="Jane Doe", pi_email="jane@example.org",
            pi_github="janedoe",
        ),
        disease=DiseaseConfig(
            name="Tuberous Sclerosis Complex",
            short_name="TSC",
            core_genes=["TSC1", "TSC2"],
            scope_drift=ScopeDriftConfig(
                threshold_pct=15.0,
                bin_size=2,
                core_mesh=["Tuberous Sclerosis", "Tuberous Sclerosis Complex 1 Protein"],
                core_keywords=["hamartin", "tuberin", "tuberous sclerosis"],
                overlap_terms=["mTORC1", "angiomyolipoma", "Lymphangioleiomyomatosis"],
            ),
        ),
    )


VOCAB = sd.ScopeVocabulary.from_config(_cfg())
PREFIX = "[EXTRACTOR] Read:"

SAMPLE_EFETCH_XML = """<?xml version="1.0" encoding="UTF-8"?>
<PubmedArticleSet>
  <PubmedArticle>
    <MedlineCitation Status="MEDLINE">
      <PMID Version="1">9242607</PMID>
      <Article>
        <ArticleTitle>Identification of the <i>TSC1</i> gene on chromosome 9q34.</ArticleTitle>
        <Abstract>
          <AbstractText Label="BACKGROUND">Tuberous sclerosis is an autosomal dominant disorder.</AbstractText>
          <AbstractText Label="RESULTS">TSC1 encodes hamartin.</AbstractText>
        </Abstract>
      </Article>
      <MeshHeadingList>
        <MeshHeading>
          <DescriptorName UI="D014402" MajorTopicYN="N">Tuberous Sclerosis</DescriptorName>
          <QualifierName UI="Q000235" MajorTopicYN="Y">genetics</QualifierName>
        </MeshHeading>
        <MeshHeading>
          <DescriptorName UI="D002894" MajorTopicYN="Y">Chromosomes, Human, Pair 9</DescriptorName>
        </MeshHeading>
        <MeshHeading>
          <DescriptorName UI="D006801" MajorTopicYN="N">Humans</DescriptorName>
        </MeshHeading>
      </MeshHeadingList>
      <KeywordList>
        <Keyword MajorTopicYN="N">hamartin</Keyword>
        <Keyword MajorTopicYN="N">positional cloning</Keyword>
      </KeywordList>
    </MedlineCitation>
  </PubmedArticle>
  <PubmedBookArticle>
    <BookDocument>
      <PMID Version="1">20301399</PMID>
      <Book><BookTitle>GeneReviews</BookTitle></Book>
      <ArticleTitle>Tuberous Sclerosis Complex</ArticleTitle>
      <Abstract><AbstractText>TSC involves hamartomas in multiple organ systems.</AbstractText></Abstract>
      <KeywordList><Keyword>TSC</Keyword></KeywordList>
    </BookDocument>
  </PubmedBookArticle>
</PubmedArticleSet>
"""


def test_parse_efetch_xml_articles_and_book_articles() -> None:
    parsed = sd.parse_efetch_xml(SAMPLE_EFETCH_XML)
    assert set(parsed) == {"9242607", "20301399"}
    art = parsed["9242607"]
    assert art.title == "Identification of the TSC1 gene on chromosome 9q34."
    assert "TSC1 encodes hamartin" in art.abstract
    assert "Tuberous Sclerosis" in art.mesh_descriptors
    assert set(art.major_mesh_descriptors) == {"Tuberous Sclerosis", "Chromosomes, Human, Pair 9"}
    assert art.keywords == ("hamartin", "positional cloning")
    book = parsed["20301399"]
    assert book.title == "Tuberous Sclerosis Complex" and book.keywords == ("TSC",)
    assert sd.parse_efetch_xml("") == {}


def test_extract_pmid_and_queue_parsing() -> None:
    issues = [
        {"number": 188, "state": "OPEN", "title": f"{PREFIX} Book chapter on TSC",
         "body": "**PMID:** none (book chapter; see related PMID:23987512)"},
        {"number": 24, "state": "CLOSED", "title": f"{PREFIX} Northrup H 2013 — PMID:23987512", "body": ""},
        {"number": 39, "state": "OPEN", "title": f"{PREFIX} Curatolo P 2008",
         "body": "**Title:** TSC\n**PMID:** 18722871\n"},
        {"number": 578, "state": "OPEN", "title": f"{PREFIX} Krueger 2010 — OA", "body": "### PMID\n\n21047224\n"},
        {"number": 599, "state": "OPEN", "title": f"{PREFIX} Duplicate of 24 — PMID:23987512", "body": ""},
        {"number": 10, "state": "CLOSED", "title": "[CURATOR] Fix validator", "body": "PMID:99999999"},
    ]
    assert sd.queue_title_prefix(_cfg()) == PREFIX
    records = sd.parse_queue_issues(issues, PREFIX)
    assert [r.issue_number for r in records] == [24, 39, 188, 578]
    assert [r.pmid for r in records] == ["23987512", "18722871", None, "21047224"]


def test_parse_accepted_claims_archive_orders_by_earliest_claim() -> None:
    buf = io.BytesIO()
    files = {
        "claims/accepted/.gitkeep": b"",
        "claims/accepted/C0015.json": json.dumps({"claim_id": "C0015", "source_pmid": "8269512", "source_title": "ECTS 1993"}).encode(),
        "claims/accepted/C0002.json": json.dumps({"claim_id": "C0002", "source_pmid": "PMID:9242607", "source_title": "vS 1997"}).encode(),
        "claims/accepted/C0008.json": json.dumps({"claim_id": "C0008", "source_pmid": "8269512"}).encode(),
        "claims/accepted/C0004.json": json.dumps({"claim_id": "C0004", "source_pmid": "9242607"}).encode(),
    }
    with tarfile.open(fileobj=buf, mode="w") as tf:
        for name, data in files.items():
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    records = sd.parse_accepted_claims_archive(buf.getvalue())
    assert [(r.pmid, r.first_claim_num, r.claim_count) for r in records] == [("9242607", 2, 2), ("8269512", 8, 2)]
    assert records[1].fallback_title == "ECTS 1993"


def test_load_accepted_corpus_from_working_tree(tmp_path: Path) -> None:
    acc = tmp_path / "claims" / "accepted"
    acc.mkdir(parents=True)
    (acc / "C0003.json").write_text(json.dumps({"claim_id": "C0003", "source_pmid": "PMID:1"}), encoding="utf-8")
    (acc / "C0001.json").write_text(json.dumps({"claim_id": "C0001", "source_pmid": "PMID:2"}), encoding="utf-8")
    (acc / "bad.json").write_text("{", encoding="utf-8")
    assert [r.pmid for r in sd.load_accepted_corpus(tmp_path)] == ["2", "1"]


M = sd.PaperMeta


@pytest.mark.parametrize(
    ("meta", "expected", "reason_prefix"),
    [
        # 1. Core MeSH wins even with an unrelated title
        (M("1", "Cognitive outcomes in children", mesh_descriptors=("Humans", "Tuberous Sclerosis")),
         "core_disease", "mesh:Tuberous Sclerosis"),
        # 2. Core gene in title (disease name, short name and core genes are core keywords by default)
        (M("2", "Identification of the TSC2 tumour suppressor gene"), "core_disease", "title:TSC2"),
        (M("3", "Long-term outcomes in TSC"), "core_disease", "title:TSC"),
        # 2b. Model system + core keyword in abstract beats sporadic-cancer MeSH
        (M("4", "Renal carcinoma in a rat model", abstract="Eker rats carry a Tsc2 germline mutation.",
           mesh_descriptors=("Animals", "Rats", "Kidney Neoplasms")), "core_disease", "model_abstract:TSC2"),
        # 2c. Overlap condition + core keyword in abstract
        (M("5", "Lymphangioleiomyomatosis registry", abstract="Includes women with sporadic disease and TSC.",
           mesh_descriptors=("Humans", "Breast Neoplasms")), "core_disease", "overlap_abstract:TSC"),
        # 3. Sporadic cancer MeSH with a somatic core-gene mention -> drift
        (M("6", "A landscape of driver mutations in melanoma.", abstract="Somatic TSC2 and NRAS mutations.",
           mesh_descriptors=("Humans", "Melanoma")), "flagged_drift", "sporadic_cancer_mesh:Melanoma"),
        # 4. Core keyword in abstract only
        (M("7", "Carboplatin for paediatric brain tumours", abstract="Including 5 children with TSC.",
           mesh_descriptors=("Humans", "Child")), "core_disease", "abstract_or_kw:TSC"),
        # 5. Overlap biology without disease signal -> broad
        (M("8", "Hyperactive mTORC1 signalling in kidney"), "broad_pathway_or_model", "broad_text:mTORC1"),
        (M("9", "A case series", mesh_descriptors=("Humans", "Angiomyolipoma")),
         "broad_pathway_or_model", "broad_mesh:Angiomyolipoma"),
        # 6. No signal anywhere
        (M("10", "Validating a quality of life questionnaire in preschool children."),
         "flagged_drift", "no_core_signal"),
        # Strict alphanumeric boundaries: TSC22D1 / PTSC must not match TSC
        (M("11", "TSC22D1 regulates PTSC differentiation"), "flagged_drift", "no_core_signal"),
    ],
)
def test_classify_paper(meta, expected, reason_prefix) -> None:
    category, reason = sd.classify_paper(meta, VOCAB)
    assert category == expected
    assert reason.startswith(reason_prefix)


def test_plots_classify_paper_scope_wraps_scope_drift() -> None:
    scope = _cfg().disease.scope_drift
    assert P.classify_paper_scope(title="Hamartin binds tuberin", scope_cfg=scope)[0] == "core_disease"
    assert P.classify_paper_scope(title="mTORC1 in kidney", scope_cfg=scope)[0] == "broad_pathway_or_model"
    assert P.classify_paper_scope(title="Bacterial DNA gyrase", scope_cfg=scope)[0] == "flagged_drift"


def test_bin_records() -> None:
    assert [len(b) for b in sd.bin_records(list(range(200)), bin_size=100)] == [100, 100]
    assert [len(b) for b in sd.bin_records(list(range(254)), bin_size=100)] == [100, 100, 54]
    assert sd.bin_records([], bin_size=100) == []
    with pytest.raises(ValueError):
        sd.bin_records([1, 2], bin_size=0)


METADATA = {
    "100001": M("100001", "TSC1 gene", mesh_descriptors=("Tuberous Sclerosis",)),
    "100002": M("100002", "Angiomyolipoma", mesh_descriptors=("Angiomyolipoma",)),
    "100003": M("100003", "Melanoma A", mesh_descriptors=("Melanoma",)),
    "100004": M("100004", "Melanoma B", mesh_descriptors=("Melanoma",)),
}


def test_summarize_cohorts_and_flagged_open_issues() -> None:
    queue = [
        sd.QueueRecord(14, "CLOSED", "TSC1", "100001"), sd.QueueRecord(50, "OPEN", "AML", "100002"),
        sd.QueueRecord(99, "CLOSED", "Melanoma closed", "100003"), sd.QueueRecord(120, "OPEN", "Melanoma open", "100004"),
    ]
    q = sd.summarize_queue_cohorts(queue, METADATA, VOCAB, bin_size=2)
    assert len(q) == 2
    assert (q[0].core_disease, q[0].broad_pathway_or_model, q[0].flagged_drift) == (1, 1, 0)
    assert (q[0].start_issue, q[0].end_issue) == (14, 50)
    assert (q[1].flagged_drift, q[1].drift_pct) == (2, 100.0)
    flagged = sd.collect_flagged_open_issues(q)
    assert [(f["issue_number"], f["wave"], f["pmid"]) for f in flagged] == [(120, 2, "100004")]

    corpus = [sd.CorpusRecord("100001", 1, 12), sd.CorpusRecord("100002", 15, 5)]
    c = sd.summarize_corpus_cohorts(corpus, METADATA, VOCAB, bin_size=100)
    assert (len(c), c[0].total, c[0].total_claims, c[0].drift_pct) == (1, 2, 17, 0.0)


def test_consolidate_cohorts_keeps_small_and_merges_history_above_four() -> None:
    def wave(i: int) -> sd.CohortStats:
        return sd.CohortStats(
            wave_index=i, start_rank=(i - 1) * 100 + 1, end_rank=i * 100, total=100, core_disease=90 - i,
            broad_pathway_or_model=5, flagged_drift=5 + i, total_claims=1000 + i, start_issue=i * 10,
            end_issue=i * 10 + 9,
        )

    four = [wave(i) for i in range(1, 5)]
    assert all(c.consolidated_end_wave is None for c in sd.consolidate_cohorts(four, max_bars=4))
    seven = [wave(i) for i in range(1, 8)]
    merged = sd.consolidate_cohorts(seven, max_bars=4)
    hist = merged[0]
    assert (hist.wave_index, hist.consolidated_end_wave) == (1, 4)
    assert (hist.start_rank, hist.end_rank, hist.total) == (1, 400, 400)
    assert (hist.start_issue, hist.end_issue) == (10, 49)
    assert hist.flagged_drift == sum(w.flagged_drift for w in seven[:4])
    assert hist.total_claims == sum(w.total_claims for w in seven[:4])
    assert [c.wave_index for c in merged[1:]] == [5, 6, 7]
    with pytest.raises(ValueError):
        sd.consolidate_cohorts(seven, max_bars=1)


class _Resp:
    def __init__(self, status: int, content: bytes = b"") -> None:
        self.status_code, self.content = status, content

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            import requests

            raise requests.HTTPError(str(self.status_code))


class _Session:
    def __init__(self, responses: list[_Resp]) -> None:
        self.responses, self.calls = responses, []

    def post(self, url, data=None, timeout=None):
        self.calls.append(data)
        return self.responses.pop(0)


def test_fetch_pubmed_metadata_batches_and_retries(monkeypatch) -> None:
    monkeypatch.setattr(sd.time, "sleep", lambda *_: None)
    xml = SAMPLE_EFETCH_XML.encode()
    session = _Session([_Resp(503), _Resp(200, xml), _Resp(200, b"")])
    out = sd.fetch_pubmed_metadata(
        ["9242607", "20301399", "x", "9242607", "1"], batch_size=2, session=session, api_key="", tool="tsc-kb",
        email="jane@example.org",
    )
    assert set(out) == {"9242607", "20301399"}
    assert [c["id"] for c in session.calls] == ["1,9242607", "1,9242607", "20301399"]
    assert session.calls[0]["tool"] == "tsc-kb" and session.calls[0]["email"] == "jane@example.org"
    assert "api_key" not in session.calls[0]


def _issues() -> list[dict]:
    return [
        {"number": n, "state": st, "title": f"{PREFIX} paper — PMID:{p}", "body": ""}
        for n, st, p in ((14, "CLOSED", "100001"), (50, "OPEN", "100002"), (99, "CLOSED", "100003"), (120, "OPEN", "100004"))
    ]


def test_generate_scope_drift_skips_without_fetch(tmp_path: Path) -> None:
    assert sd.generate_scope_drift_figure(tmp_path, _cfg(), fetch=False) == {"skipped": True, "reason": "no_fetch"}


@pytest.mark.skipif(not HAS_MPL, reason="matplotlib is installed only with `--extra docs`")
def test_generate_scope_drift_figure_offline(tmp_path: Path) -> None:
    acc = tmp_path / "claims" / "accepted"
    acc.mkdir(parents=True)
    for i, pmid in enumerate(("100001", "100001", "100002", "100003"), start=1):
        (acc / f"C000{i}.json").write_text(json.dumps({"claim_id": f"C000{i}", "source_pmid": f"PMID:{pmid}"}))
    res = sd.generate_scope_drift_figure(
        tmp_path, _cfg(), issues=_issues(), metadata=METADATA, json_out=tmp_path / "drift.json",
        as_of_date="2026-12-20",
    )
    png = tmp_path / "docs" / "scope_drift.png"
    assert res["output"] == str(png) and png.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    assert (res["queue_total_papers"], res["corpus_total_papers"], res["corpus_total_claims"]) == (4, 3, 4)
    assert [c["drift_pct"] for c in res["queue_cohorts"]] == [0.0, 100.0]
    assert res["alerts"] == ["queue wave 2", "corpus cohort 2"]
    payload = json.loads((tmp_path / "drift.json").read_text())
    assert payload["as_of_date"] == "2026-12-20"
    assert [p["pmid"] for p in payload["flagged_corpus_papers"]] == ["100003"]


@pytest.mark.skipif(not HAS_MPL, reason="matplotlib is installed only with `--extra docs`")
def test_render_figure_is_deterministic(tmp_path: Path) -> None:
    q = [
        sd.CohortStats(1, 1, 100, 100, 99, 1, 0, start_issue=14, end_issue=233),
        sd.CohortStats(2, 101, 160, 60, 45, 3, 12, start_issue=234, end_issue=410),
    ]
    c = [sd.CohortStats(1, 1, 100, 100, 98, 1, 1, total_claims=1500)]
    a, b = tmp_path / "a.png", tmp_path / "b.png"
    for out in (a, b):
        sd.render_figure(q, c, out, project="tsc-kb", disease_label="TSC", queue_prefix=PREFIX, threshold=15.0,
                         bin_size=100, as_of_date="2026-12-12")
    raw = a.read_bytes()
    assert raw.startswith(b"\x89PNG\r\n\x1a\n") and len(raw) > 10_000
    assert raw == b.read_bytes()


def test_plots_records_scope_drift_failure_without_raising(tmp_path: Path, monkeypatch) -> None:
    def boom(*_a, **_k):
        raise RuntimeError("NCBI down")

    monkeypatch.setattr(sd, "generate_scope_drift_figure", boom)
    summary = P.generate_all_literature_plots(tmp_path, _cfg(), fetch_missing=True, graph=False)
    assert summary["reason"] == "no_processed_papers"
    assert summary["scope_drift"] == {"error": "RuntimeError: NCBI down"}
