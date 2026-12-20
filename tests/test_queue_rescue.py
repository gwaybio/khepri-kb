"""Offline tests for the Unpaywall OA rescue in the paper queue (no network, no gh mutations)."""
from __future__ import annotations

from pathlib import Path

import pytest

from khepri.cli import main as khepri_main
from khepri.config import load_config
from khepri.core import queue as q


def _init(target: Path) -> Path:
    assert khepri_main([
        "init", str(target), "--slug", "tsc-kb", "--disease", "Tuberous Sclerosis Complex",
        "--short-name", "TSC", "--repo", "example-org/tsc-kb", "--pi-name", "Jane Doe",
        "--pi-email", "jane@example.org", "--pi-github", "janedoe",
    ]) == 0
    return target


@pytest.fixture(scope="module")
def repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = _init(tmp_path_factory.mktemp("rescue") / "repo")
    processed = root / "literature" / "processed.md"
    processed.parent.mkdir(parents=True, exist_ok=True)
    processed.write_text(
        processed.read_text(encoding="utf-8") + "\n| Already 2020 | PMID:22222222 | 3 |\n"
        if processed.exists() else "| Already 2020 | PMID:22222222 | 3 |\n",
        encoding="utf-8",
    )
    return root


def _issue(num: int, title: str, body: str, tag: str) -> dict:
    return {"number": num, "state": "OPEN", "title": f"[{tag}] Read: {title}", "body": body,
            "labels": [{"name": "extractor"}]}


def test_issue_with_unpaywall_pdf_body_counts_as_oa_ready() -> None:
    issue = {"number": 500, "state": "OPEN", "title": "[EXTRACTOR] Read: Gold OA study — PMID:90000010",
             "body": "**Full text status:** READY — Unpaywall OA PDF verified "
                     "(Unpaywall PDF: https://journal.example/pdf)", "labels": []}
    assert q._issue_is_oa_ready(issue) is True
    assert q._issue_is_oa_ready({**issue, "body": "**Full text status:** NOT READY"}) is False


def test_queue_cited_promotes_verified_unpaywall_pdf_to_oa(repo: Path) -> None:
    cfg = load_config(repo)
    meta = {
        "90000009": {"pmid": "90000009", "title": "Gold OA study.", "journal": "Cancers (Basel)",
                     "year": "2024", "authors": ["Alpha A", "Beta B"], "doi": "10.3390/cancers16010001",
                     "pmcid": None},
        "90000010": {"pmid": "90000010", "title": "Paywalled study.", "journal": "Closed J", "year": "2024",
                     "authors": ["Gamma G"], "doi": "10.1000/closed", "pmcid": None},
    }
    pdf = "https://journal.example/16/1/1/pdf"
    seen: list[str] = []

    def resolver(doi: str) -> str | None:
        seen.append(doi)
        return pdf if doi == "10.3390/cancers16010001" else None

    res = q.queue_cited_pmids(
        ["90000009", "90000010"], repo_root=repo, cfg=cfg, source_issue=40, oa_only=True, dry_run=True,
        issues=[], verifier=lambda p: meta[p], unpaywall_resolver=resolver, sleep_seconds=0, fetch=False,
    )
    assert [c["pmid"] for c in res["created"]] == ["90000009"]
    assert res["created"][0]["access"] == "OA" and "— OA" in res["created"][0]["title"]
    assert res["skipped_non_oa"] == ["90000010"]
    assert seen == ["10.3390/cancers16010001", "10.1000/closed"]

    title, body, tag = q.format_extractor_issue(
        {**meta["90000009"], "unpaywall_pdf_url": pdf}, cfg=cfg, source_issue=40
    )
    assert tag == "OA" and "— OA" in title
    assert f"Unpaywall PDF: {pdf}" in body
    assert "@" not in title and "@" not in body


def test_queue_cited_opens_paywalled_issues_by_default_and_survives_resolver_errors(repo: Path) -> None:
    cfg = load_config(repo)
    meta = {"pmid": "90000011", "title": "Closed study.", "journal": "J", "year": "2023",
            "authors": ["Delta D"], "doi": "10.1000/x", "pmcid": None}

    def boom(doi: str) -> str | None:
        raise ConnectionError("unpaywall down")

    res = q.queue_cited_pmids(
        ["90000011"], repo_root=repo, cfg=cfg, dry_run=True, issues=[], verifier=lambda p: meta,
        unpaywall_resolver=boom, sleep_seconds=0, fetch=False,
    )
    assert [c["access"] for c in res["created"]] == ["PAYWALLED"]
    assert res["skipped_non_oa"] == []


def test_pmc_papers_skip_the_unpaywall_lookup(repo: Path) -> None:
    cfg = load_config(repo)
    meta = {"pmid": "90000012", "title": "PMC study.", "journal": "J", "year": "2023",
            "authors": ["Eps E"], "doi": "10.1000/pmc", "pmcid": "PMC123"}

    def never(doi: str) -> str | None:
        raise AssertionError("PMC papers need no Unpaywall lookup")

    res = q.queue_cited_pmids(
        ["90000012"], repo_root=repo, cfg=cfg, oa_only=True, dry_run=True, issues=[],
        verifier=lambda p: meta, unpaywall_resolver=never, sleep_seconds=0, fetch=False,
    )
    assert [c["access"] for c in res["created"]] == ["OA"]


def test_extract_doi_and_promote_title() -> None:
    assert q.extract_doi_from_issue({"body": "**DOI:** 10.3390/cancers16010005."}) == "10.3390/cancers16010005"
    assert q.extract_doi_from_issue({"body": "no identifier here"}) is None
    assert q.promote_title_to_oa("[EXTRACTOR] Read: X — PMID:1 — PAYWALLED") == "[EXTRACTOR] Read: X — PMID:1 — OA"
    assert q.promote_title_to_oa("[EXTRACTOR] Read: X - Publisher-OA") == "[EXTRACTOR] Read: X — OA"
    assert q.promote_title_to_oa("[EXTRACTOR] Read: X — OA") == "[EXTRACTOR] Read: X — OA"
    assert q.promote_title_to_oa("[EXTRACTOR] Read: X") == "[EXTRACTOR] Read: X — OA"


def _rescue_issues(tag: str) -> list[dict]:
    return [
        _issue(100, "Already OA — PMID:81000001 — OA", "PMC111", tag),
        _issue(101, "Already processed — PMID:22222222 — PAYWALLED", "**DOI:** 10.3390/already", tag),
        _issue(102, "No DOI — PMID:81000002 — PAYWALLED", "**Full text status:** NOT READY", tag),
        _issue(103, "Not OA — PMID:81000003 — PAYWALLED", "**DOI:** 10.1000/closed", tag),
        _issue(104, "Blocked 403 — PMID:81000004 — PAYWALLED", "**DOI:** 10.1000/blocked403", tag),
        _issue(105, "Gold OA — PMID:81000005 — PAYWALLED", "**DOI:** 10.3390/cancers16010005", tag),
        {**_issue(106, "Closed issue — PMID:81000006 — PAYWALLED", "**DOI:** 10.3390/x", tag), "state": "CLOSED"},
        _issue(107, "Other role — PMID:81000007", "**DOI:** 10.3390/y", "GROUNDER"),
    ]


def _lookup(doi: str) -> str | None:
    return {"10.1000/blocked403": "https://blocked.example/403/pdf",
            "10.3390/cancers16010005": "https://journal.example/16/1/5/pdf"}.get(doi)


def test_rescue_paywalled_dry_run_never_calls_gh(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = load_config(repo)
    real_run = q.subprocess.run

    def no_gh(cmd, *a, **kw):
        if cmd and cmd[0] == "gh":
            raise AssertionError("dry run must never call gh")
        return real_run(cmd, *a, **kw)

    monkeypatch.setattr(q.subprocess, "run", no_gh)
    asked: list[list[str]] = []
    report = q.rescue_paywalled_issues(
        repo, cfg, _rescue_issues(cfg.agent("extractor").tag), limit=10, apply=False, pace_seconds=0,
        fetch=False, doi_fetcher=lambda pmids: asked.append(pmids) or {},
        unpaywall_lookup=_lookup, pdf_verifier=lambda url: url.startswith("https://journal.example/"),
    )
    assert asked == [["81000002"]]
    assert report["dry_run"] is True
    assert report["scanned"] == 4
    assert report["checked_with_doi"] == 3
    assert (report["skipped_no_doi"], report["skipped_not_oa"], report["skipped_non_pdf"]) == (1, 1, 1)
    assert report["rescued_count"] == 1
    entry = report["rescued"][0]
    assert entry["issue_number"] == 105 and entry["applied"] is False
    assert entry["new_title"].endswith("Gold OA — PMID:81000005 — OA")


def test_rescue_paywalled_apply_renames_labels_and_comments(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = load_config(repo)
    real_run = q.subprocess.run
    gh_calls: list[list[str]] = []

    def fake_run(cmd, *a, **kw):
        if cmd and cmd[0] == "gh":
            gh_calls.append(list(cmd))
            return q.subprocess.CompletedProcess(cmd, 0, "", "")
        return real_run(cmd, *a, **kw)

    monkeypatch.setattr(q.subprocess, "run", fake_run)
    report = q.rescue_paywalled_issues(
        repo, cfg, _rescue_issues(cfg.agent("extractor").tag), apply=True, pace_seconds=0, fetch=False,
        doi_fetcher=lambda pmids: {"81000002": "10.3390/fetched"},
        unpaywall_lookup=lambda doi: f"https://journal.example/{doi}/pdf" if doi.startswith("10.3390/") else None,
        pdf_verifier=lambda url: True,
    )
    assert sorted(e["issue_number"] for e in report["rescued"]) == [102, 105]
    assert all(e["applied"] for e in report["rescued"])
    edits = [c for c in gh_calls if c[:3] == ["gh", "issue", "edit"]]
    comments = [c for c in gh_calls if c[:3] == ["gh", "issue", "comment"]]
    assert len(edits) == len(comments) == 2
    assert all("--add-label" in c and "ready" in c for c in edits)
    body = comments[0][comments[0].index("--body") + 1]
    assert body.startswith(f"[{cfg.agent('orchestrator').name}] STATUS:")
    assert "Unpaywall PDF: https://journal.example/" in body and "@" not in body


def test_fetch_dois_for_pmids_parses_esummary_and_tolerates_failures(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import requests

    cfg = load_config(repo)

    class Resp:
        def __init__(self, status: int, data: dict) -> None:
            self.status_code, self._data = status, data

        def json(self) -> dict:
            return self._data

    calls: list[dict] = []

    def fake_post(url, data=None, headers=None, timeout=None):
        calls.append(data)
        if len(calls) == 1:
            return Resp(200, {"result": {
                "111": {"articleids": [{"idtype": "pubmed", "value": "111"}, {"idtype": "doi", "value": " 10.1/a "}]},
                "222": {"articleids": [{"idtype": "pmc", "value": "PMC1"}]},
            }})
        raise requests.ConnectionError("network down")

    monkeypatch.setattr(requests, "post", fake_post)
    pmids = ["111", "222"] + [str(300 + i) for i in range(199)]  # two esummary batches
    out = q.fetch_dois_for_pmids(pmids, cfg)
    assert out == {"111": "10.1/a"}
    assert len(calls) == 2
    assert calls[0]["tool"] == cfg.project.slug and calls[0]["email"] == cfg.project.pi_email
