"""PubMed-MeSH-backed N-paper scope drift health check (docs/scope_drift.png).

Scope drift is measured across consecutive N-paper cohorts (`disease.scope_drift.bin_size`, default 100):
  - Panel A: the reading queue — `[<EXTRACTOR TAG>] Read:` GitHub issues ordered by issue number
  - Panel B: the accepted corpus — distinct papers in `claims/accepted/*.json`, ordered by their
    earliest accepted claim number

Each paper is classified from its PubMed record (MeSH descriptors, title, abstract, keywords) as
`core_disease`, `broad_pathway_or_model`, or `flagged_drift` using the `disease.scope_drift` vocabulary in
khepri.yaml (`core_mesh`, `core_keywords`, `overlap_terms`). Metadata comes from NCBI E-utilities
efetch in batched POST requests (~200 PMIDs/request). A cohort at or above `threshold_pct` drift calls
for a human scope review.

Plotting needs the docs extra (`uv sync --extra docs`); classification and parsing do not.
"""
from __future__ import annotations

import io
import json
import os
import re
import subprocess
import sys
import tarfile
import time
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

EFETCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
SCOPE_DRIFT_PNG = Path("docs") / "scope_drift.png"
DEFAULT_BIN_SIZE = 100
DEFAULT_THRESHOLD = 15.0
CATEGORIES = ("core_disease", "broad_pathway_or_model", "flagged_drift")

# High-contrast GitHub-dark palette
PALETTE = {
    "bg": "#0d1117",
    "surface": "#161b22",
    "border": "#30363d",
    "text": "#f0f6fc",
    "subtext": "#c9d1d9",
    "muted": "#8b949e",
    "amber": "#f0883e",
    "green": "#3fb950",
    "coral": "#ff8b6a",
    "red": "#f85149",
    "teal": "#2ea885",
    "slate_blue": "#4c82c4",
}
SANS = "DejaVu Sans"
MONO = "DejaVu Sans Mono"

# ---------------------------------------------------------------------------
# PMID extraction patterns
# ---------------------------------------------------------------------------
_TITLE_PMID_RE = re.compile(r"\bPMID[:\s]+(\d{5,9})\b", re.IGNORECASE)
_HEADER_PMID_RE = re.compile(r"###\s+PMID\s*\n+\s*(?:PMID:\s*)?(\d{5,9})\b", re.IGNORECASE)
_HEADER_NO_PMID_RE = re.compile(r"###\s+PMID\s*\n+\s*(?:none|n/?a|pending|unknown)\b", re.IGNORECASE)
_BOLD_PMID_RE = re.compile(r"\*\*PMID:\*\*\s*(?:PMID:\s*)?(\d{5,9})\b", re.IGNORECASE)
_BOLD_NO_PMID_RE = re.compile(r"\*\*PMID:\*\*\s*(?:none|n/?a|pending|unknown)\b", re.IGNORECASE)
_BODY_PMID_RE = re.compile(r"\bPMID[:\s]+(\d{5,9})\b", re.IGNORECASE)

# ---------------------------------------------------------------------------
# Disease-independent vocabularies (the disease-specific ones come from khepri.yaml)
# ---------------------------------------------------------------------------
# Sporadic cancer MeSH descriptors: likely somatic / pan-cancer drift when no core MeSH and no core
# title term is present. Override per repo with `disease.scope_drift.drift_mesh` (when configured).
SPORADIC_CANCER_MESH: frozenset[str] = frozenset(
    {
        "melanoma", "skin neoplasms", "leukemia, myeloid, acute", "breast neoplasms", "colorectal neoplasms",
        "colon neoplasms", "rectal neoplasms", "lung neoplasms", "carcinoma, non-small-cell lung",
        "ovarian neoplasms", "prostatic neoplasms", "urinary bladder neoplasms", "glioblastoma", "sarcoma",
        "stomach neoplasms", "pancreatic neoplasms", "liver neoplasms", "carcinoma, hepatocellular",
        "carcinoma, renal cell", "kidney neoplasms", "esophageal neoplasms", "thyroid neoplasms",
        "endometrial neoplasms", "uterine cervical neoplasms", "multiple myeloma", "lymphoma",
        "leukemia, lymphocytic, chronic, b-cell",
    }
)
# Model-system MeSH: disease-keyword papers in model organisms count as core even when their
# tumour/phenotype MeSH looks like a sporadic condition.
MODEL_SYSTEM_MESH: frozenset[str] = frozenset(
    {
        "mice", "mice, knockout", "mice, transgenic", "mice, mutant strains", "disease models, animal",
        "models, animal", "models, genetic", "drosophila", "drosophila melanogaster", "drosophila proteins",
        "saccharomyces cerevisiae", "saccharomyces cerevisiae proteins", "yeasts", "schizosaccharomyces",
        "zebrafish", "zebrafish proteins", "rats", "swine", "caenorhabditis elegans",
    }
)
_MODEL_SYSTEM_TEXT_RE = re.compile(
    r"\b(?:drosophila|saccharomyces\s+cerevisiae|budding\s+yeast|zebrafish|danio\s+rerio|"
    r"caenorhabditis|c\.\s*elegans|knockout\s+mice|mouse\s+models?|murine\s+models?)\b",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class PaperMeta:
    pmid: str
    title: str = ""
    abstract: str = ""
    mesh_descriptors: tuple[str, ...] = ()
    major_mesh_descriptors: tuple[str, ...] = ()
    keywords: tuple[str, ...] = ()


@dataclass(frozen=True)
class QueueRecord:
    issue_number: int
    state: str
    title: str
    pmid: str | None


@dataclass(frozen=True)
class CorpusRecord:
    pmid: str
    first_claim_num: int
    claim_count: int
    fallback_title: str = ""


@dataclass(frozen=True)
class ClassifiedItem:
    key: str
    pmid: str | None
    category: str
    reason: str
    title: str
    issue_number: int | None = None
    state: str | None = None
    claim_count: int = 0


@dataclass
class CohortStats:
    wave_index: int
    start_rank: int
    end_rank: int
    total: int
    core_disease: int
    broad_pathway_or_model: int
    flagged_drift: int
    total_claims: int = 0
    start_issue: int | None = None
    end_issue: int | None = None
    consolidated_end_wave: int | None = None
    items: list[ClassifiedItem] = field(default_factory=list)

    @property
    def core_pct(self) -> float:
        return (100.0 * self.core_disease / self.total) if self.total else 0.0

    @property
    def broad_pct(self) -> float:
        return (100.0 * self.broad_pathway_or_model / self.total) if self.total else 0.0

    @property
    def drift_pct(self) -> float:
        return (100.0 * self.flagged_drift / self.total) if self.total else 0.0


# ---------------------------------------------------------------------------
# Scope vocabulary (from khepri.yaml)
# ---------------------------------------------------------------------------
def _term_re(term: str) -> re.Pattern[str]:
    """Case-insensitive match with strict alphanumeric boundaries (so a gene symbol never matches
    inside a longer symbol)."""
    return re.compile(rf"(?<![A-Za-z0-9]){re.escape(term)}(?![A-Za-z0-9])", re.IGNORECASE)


@dataclass(frozen=True)
class ScopeVocabulary:
    """Compiled classification vocabulary for one disease."""

    core_mesh: frozenset[str]
    core_terms: tuple[tuple[str, re.Pattern[str]], ...]
    overlap_mesh: frozenset[str]
    overlap_terms: tuple[tuple[str, re.Pattern[str]], ...]
    drift_mesh: frozenset[str] = SPORADIC_CANCER_MESH
    model_mesh: frozenset[str] = MODEL_SYSTEM_MESH

    @classmethod
    def build(
        cls,
        *,
        core_mesh: Iterable[str] = (),
        core_keywords: Iterable[str] = (),
        overlap_terms: Iterable[str] = (),
        drift_mesh: Iterable[str] | None = None,
    ) -> ScopeVocabulary:
        kws = list(dict.fromkeys(k.strip() for k in core_keywords if k and k.strip()))
        ovl = list(dict.fromkeys(o.strip() for o in overlap_terms if o and o.strip()))
        return cls(
            core_mesh=frozenset(m.strip().lower() for m in core_mesh if m and m.strip()),
            core_terms=tuple((k, _term_re(k)) for k in kws),
            overlap_mesh=frozenset(o.lower() for o in ovl),
            overlap_terms=tuple((o, _term_re(o)) for o in ovl),
            drift_mesh=SPORADIC_CANCER_MESH if drift_mesh is None else frozenset(m.lower() for m in drift_mesh),
        )

    @classmethod
    def from_scope_config(cls, scope_cfg: Any, *, extra_core_keywords: Iterable[str] = ()) -> ScopeVocabulary:
        return cls.build(
            core_mesh=scope_cfg.core_mesh,
            core_keywords=[*scope_cfg.core_keywords, *extra_core_keywords],
            overlap_terms=scope_cfg.overlap_terms,
            drift_mesh=getattr(scope_cfg, "drift_mesh", None) or None,
        )

    @classmethod
    def from_config(cls, cfg: Any) -> ScopeVocabulary:
        """Disease vocabulary: `disease.scope_drift` plus the disease name, short name and core genes."""
        d = cfg.disease
        return cls.from_scope_config(
            d.scope_drift, extra_core_keywords=[d.short_name, d.name, *getattr(d, "core_genes", [])]
        )


# ---------------------------------------------------------------------------
# Data loading
# ---------------------------------------------------------------------------
def normalize_pmid(raw: str | int | None) -> str | None:
    """Return numeric PMID digits or None."""
    if raw is None:
        return None
    s = str(raw).strip()
    if s.upper().startswith("PMID:"):
        s = s[5:].strip()
    return s if s.isdigit() else None


def queue_title_prefix(cfg: Any) -> str:
    """Title prefix of reading-queue issues (matches khepri.core.queue)."""
    return f"[{cfg.agent('extractor').tag}] Read:"


def extract_pmid_from_issue(issue: Mapping[str, Any]) -> str | None:
    """PMID from a reading-queue issue's title or body.

    Respects explicit `**PMID:** none` / `### PMID\\n\\nnone` markers so book chapters without a PubMed
    record do not inherit a PMID cited in the body text.
    """
    title = str(issue.get("title") or "")
    body = str(issue.get("body") or "")
    m = _TITLE_PMID_RE.search(title)
    if m:
        return m.group(1)
    for pattern in (_HEADER_PMID_RE, _BOLD_PMID_RE):
        m = pattern.search(body)
        if m:
            return m.group(1)
    if _HEADER_NO_PMID_RE.search(body) or _BOLD_NO_PMID_RE.search(body):
        return None
    m = _BODY_PMID_RE.search(body)
    return m.group(1) if m else None


def parse_queue_issues(issues: Sequence[Mapping[str, Any]], title_prefix: str) -> list[QueueRecord]:
    """Keep reading-queue issues, sort ascending by issue number, dedup by PMID."""
    queue = [i for i in issues if str(i.get("title") or "").strip().startswith(title_prefix)]
    queue.sort(key=lambda i: int(i["number"]))
    seen: set[str] = set()
    records: list[QueueRecord] = []
    for issue in queue:
        pmid = extract_pmid_from_issue(issue)
        if pmid is not None:
            if pmid in seen:
                continue
            seen.add(pmid)
        records.append(
            QueueRecord(
                issue_number=int(issue["number"]),
                state=str(issue.get("state") or "").upper(),
                title=str(issue.get("title") or "").strip(),
                pmid=pmid,
            )
        )
    return records


def load_queue_issues(title_prefix: str, *, repo: str | None = None, limit: int = 5000) -> list[QueueRecord]:
    """Fetch all reading-queue issues (open and closed) via `gh issue list`."""
    cmd = ["gh", "issue", "list", "--state", "all", "--limit", str(limit), "--json", "number,title,body,state"]
    if repo:
        cmd.extend(["--repo", repo])
    res = subprocess.run(cmd, check=True, capture_output=True, text=True)
    return parse_queue_issues(json.loads(res.stdout), title_prefix)


def _claim_number_from_id(claim_id: str) -> int:
    digits = re.sub(r"^\D+", "", str(claim_id).strip())
    return int(digits) if digits.isdigit() else sys.maxsize


def corpus_records_from_claims(claims: Iterable[tuple[str, Mapping[str, Any]]]) -> list[CorpusRecord]:
    """Paper records from (file stem, claim dict) pairs, ordered by earliest claim number."""
    by_pmid: dict[str, dict[str, Any]] = {}
    for stem, data in claims:
        if not isinstance(data, Mapping):
            continue
        pmid = normalize_pmid(data.get("source_pmid"))
        if not pmid:
            continue
        cnum = _claim_number_from_id(str(data.get("claim_id") or stem))
        title = str(data.get("source_title") or "").strip()
        entry = by_pmid.get(pmid)
        if entry is None:
            by_pmid[pmid] = {"first_claim_num": cnum, "claim_count": 1, "fallback_title": title}
        else:
            entry["first_claim_num"] = min(entry["first_claim_num"], cnum)
            entry["claim_count"] += 1
            if not entry["fallback_title"] and title:
                entry["fallback_title"] = title
    records = [CorpusRecord(pmid=p, **info) for p, info in by_pmid.items()]
    records.sort(key=lambda r: (r.first_claim_num, int(r.pmid)))
    return records


def parse_accepted_claims_archive(tar_bytes: bytes) -> list[CorpusRecord]:
    """Parse a `git archive <ref> claims/accepted` tar stream into paper records."""
    pairs: list[tuple[str, Any]] = []
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:*") as tf:
        for member in tf.getmembers():
            if not member.isfile() or not member.name.endswith(".json"):
                continue
            fh = tf.extractfile(member)
            if fh is None:
                continue
            try:
                pairs.append((Path(member.name).stem, json.load(fh)))
            except json.JSONDecodeError:
                continue
    return corpus_records_from_claims(pairs)


def load_accepted_corpus(repo_root: Path, git_ref: str | None = None) -> list[CorpusRecord]:
    """Accepted-corpus paper records from the working tree, or from `git_ref` via `git archive`."""
    if git_ref:
        res = subprocess.run(
            ["git", "-C", str(repo_root), "archive", git_ref, "claims/accepted"], check=True, capture_output=True
        )
        return parse_accepted_claims_archive(res.stdout)
    pairs: list[tuple[str, Any]] = []
    for f in sorted((Path(repo_root) / "claims" / "accepted").glob("*.json")):
        try:
            pairs.append((f.stem, json.loads(f.read_text(encoding="utf-8"))))
        except (json.JSONDecodeError, OSError):
            continue
    return corpus_records_from_claims(pairs)


# ---------------------------------------------------------------------------
# NCBI PubMed efetch XML parsing & batched retrieval
# ---------------------------------------------------------------------------
def _elem_text(elem: ET.Element | None) -> str:
    return "" if elem is None else " ".join("".join(elem.itertext()).split())


def parse_efetch_xml(xml_content: str | bytes) -> dict[str, PaperMeta]:
    """Parse PubMed efetch XML (`PubmedArticle` and `PubmedBookArticle`)."""
    if not xml_content:
        return {}
    root = ET.fromstring(xml_content)
    parsed: dict[str, PaperMeta] = {}
    for article in root.findall(".//PubmedArticle"):
        pmid = _elem_text(article.find("./MedlineCitation/PMID"))
        if not pmid:
            continue
        abstract = " ".join(
            p for p in (_elem_text(a) for a in article.findall("./MedlineCitation/Article/Abstract/AbstractText")) if p
        )
        mesh_all: list[str] = []
        mesh_major: list[str] = []
        for mh in article.findall("./MedlineCitation/MeshHeadingList/MeshHeading"):
            desc_el = mh.find("./DescriptorName")
            desc = _elem_text(desc_el)
            if not desc:
                continue
            mesh_all.append(desc)
            if (desc_el is not None and desc_el.attrib.get("MajorTopicYN") == "Y") or any(
                q.attrib.get("MajorTopicYN") == "Y" for q in mh.findall("./QualifierName")
            ):
                mesh_major.append(desc)
        keywords = [k for k in (_elem_text(e) for e in article.findall("./MedlineCitation/KeywordList/Keyword")) if k]
        parsed[pmid] = PaperMeta(
            pmid=pmid,
            title=_elem_text(article.find("./MedlineCitation/Article/ArticleTitle")),
            abstract=abstract,
            mesh_descriptors=tuple(mesh_all),
            major_mesh_descriptors=tuple(mesh_major),
            keywords=tuple(keywords),
        )
    for book in root.findall(".//PubmedBookArticle"):
        pmid = _elem_text(book.find("./BookDocument/PMID"))
        if not pmid or pmid in parsed:
            continue
        title = _elem_text(book.find("./BookDocument/ArticleTitle")) or _elem_text(
            book.find("./BookDocument/Book/BookTitle")
        )
        abstract = " ".join(p for p in (_elem_text(a) for a in book.findall("./BookDocument/Abstract/AbstractText")) if p)
        keywords = [k for k in (_elem_text(e) for e in book.findall("./BookDocument/KeywordList/Keyword")) if k]
        parsed[pmid] = PaperMeta(pmid=pmid, title=title, abstract=abstract, keywords=tuple(keywords))
    return parsed


def fetch_pubmed_metadata(
    pmids: Sequence[str],
    *,
    batch_size: int = 200,
    delay: float = 0.35,
    api_key: str | None = None,
    timeout: float = 45.0,
    session: Any = None,
    tool: str = "khepri-kb",
    email: str = "",
) -> dict[str, PaperMeta]:
    """Fetch PubMed XML metadata in batched POST requests (~200 PMIDs/batch), retrying transient errors."""
    import requests

    unique = sorted({p for p in pmids if p and p.isdigit()}, key=int)
    if not unique:
        return {}
    key = api_key if api_key is not None else os.environ.get("NCBI_API_KEY")
    http = session or requests.Session()
    results: dict[str, PaperMeta] = {}
    for start in range(0, len(unique), batch_size):
        payload = {"db": "pubmed", "retmode": "xml", "id": ",".join(unique[start : start + batch_size]), "tool": tool}
        if email:
            payload["email"] = email
        if key:
            payload["api_key"] = key
        last_err: Exception | None = None
        for attempt in range(3):
            try:
                resp = http.post(EFETCH_URL, data=payload, timeout=timeout)
                if resp.status_code in (429, 500, 502, 503, 504):
                    last_err = requests.HTTPError(f"efetch HTTP {resp.status_code}")
                    time.sleep(max(delay, 0.5) * (attempt + 1))
                    continue
                resp.raise_for_status()
                results.update(parse_efetch_xml(resp.content))
                last_err = None
                break
            except requests.RequestException as exc:
                last_err = exc
                time.sleep(max(delay, 0.5) * (attempt + 1))
        if last_err is not None:
            raise last_err
        if start + batch_size < len(unique) and delay > 0:
            time.sleep(delay)
    return results


# ---------------------------------------------------------------------------
# Transparent PubMed-MeSH-first classification
# ---------------------------------------------------------------------------
def classify_paper(meta: PaperMeta, vocab: ScopeVocabulary) -> tuple[str, str]:
    """Classify a paper as `core_disease`, `broad_pathway_or_model`, or `flagged_drift`; returns (category, reason).

    Order: (1) core MeSH; (2) core keyword in title; (2b) core keyword in abstract/keywords of a
    model-system paper; (2c) core keyword in abstract/keywords of an overlap-condition paper;
    (3) sporadic-cancer MeSH -> drift; (4) core keyword in abstract/keywords; (5) overlap MeSH or text
    -> broad; (6) otherwise drift.
    """
    mesh_lower = [(d, d.lower()) for d in meta.mesh_descriptors]
    title = meta.title or ""
    abstract_and_kw = " ".join(part for part in (meta.abstract, " ".join(meta.keywords)) if part)
    combined = " ".join(part for part in (title, abstract_and_kw) if part)

    for raw, low in mesh_lower:
        if low in vocab.core_mesh:
            return ("core_disease", f"mesh:{raw}")
    for label, pattern in vocab.core_terms:
        if pattern.search(title):
            return ("core_disease", f"title:{label}")

    abstract_core = next((label for label, p in vocab.core_terms if p.search(abstract_and_kw)), None)
    if abstract_core is not None:
        if any(low in vocab.model_mesh for _, low in mesh_lower) or _MODEL_SYSTEM_TEXT_RE.search(combined):
            return ("core_disease", f"model_abstract:{abstract_core}")
        if any(low in vocab.overlap_mesh for _, low in mesh_lower) or any(
            p.search(combined) for _, p in vocab.overlap_terms
        ):
            return ("core_disease", f"overlap_abstract:{abstract_core}")

    sporadic = [raw for raw, low in mesh_lower if low in vocab.drift_mesh]
    if sporadic:
        return ("flagged_drift", f"sporadic_cancer_mesh:{sporadic[0]}")
    if abstract_core is not None:
        return ("core_disease", f"abstract_or_kw:{abstract_core}")

    for raw, low in mesh_lower:
        if low in vocab.overlap_mesh:
            return ("broad_pathway_or_model", f"broad_mesh:{raw}")
    for label, pattern in vocab.overlap_terms:
        if pattern.search(combined):
            return ("broad_pathway_or_model", f"broad_text:{label}")
    return ("flagged_drift", "no_core_signal")


# ---------------------------------------------------------------------------
# Binning & cohort summarization
# ---------------------------------------------------------------------------
def bin_records(records: Sequence[Any], bin_size: int = DEFAULT_BIN_SIZE) -> list[list[Any]]:
    """Split ordered records into consecutive `bin_size`-item cohorts."""
    if bin_size <= 0:
        raise ValueError(f"bin_size must be positive, got {bin_size}")
    return [list(records[i : i + bin_size]) for i in range(0, len(records), bin_size)]


def _cohort(idx: int, bin_size: int, chunk: list[Any], items: list[ClassifiedItem], **extra: Any) -> CohortStats:
    start_rank = (idx - 1) * bin_size + 1
    counts = {c: sum(1 for it in items if it.category == c) for c in CATEGORIES}
    return CohortStats(
        wave_index=idx,
        start_rank=start_rank,
        end_rank=start_rank + len(chunk) - 1,
        total=len(chunk),
        items=items,
        **counts,
        **extra,
    )


def summarize_queue_cohorts(
    records: Sequence[QueueRecord],
    metadata: Mapping[str, PaperMeta],
    vocab: ScopeVocabulary,
    *,
    bin_size: int = DEFAULT_BIN_SIZE,
) -> list[CohortStats]:
    """Classify and aggregate ordered reading-queue papers into N-paper waves."""
    cohorts: list[CohortStats] = []
    for idx, chunk in enumerate(bin_records(records, bin_size=bin_size), start=1):
        items: list[ClassifiedItem] = []
        for rec in chunk:
            meta = metadata.get(rec.pmid) if rec.pmid else None
            meta = meta or PaperMeta(pmid=rec.pmid or "", title=rec.title)
            category, reason = classify_paper(meta, vocab)
            items.append(ClassifiedItem(
                key=rec.pmid or f"issue:{rec.issue_number}", pmid=rec.pmid, category=category, reason=reason,
                title=meta.title or rec.title, issue_number=rec.issue_number, state=rec.state,
            ))
        cohorts.append(_cohort(idx, bin_size, chunk, items,
                               start_issue=chunk[0].issue_number, end_issue=chunk[-1].issue_number))
    return cohorts


def summarize_corpus_cohorts(
    records: Sequence[CorpusRecord],
    metadata: Mapping[str, PaperMeta],
    vocab: ScopeVocabulary,
    *,
    bin_size: int = DEFAULT_BIN_SIZE,
) -> list[CohortStats]:
    """Classify and aggregate ordered accepted-corpus papers into N-paper cohorts."""
    cohorts: list[CohortStats] = []
    for idx, chunk in enumerate(bin_records(records, bin_size=bin_size), start=1):
        items: list[ClassifiedItem] = []
        for rec in chunk:
            meta = metadata.get(rec.pmid, PaperMeta(pmid=rec.pmid, title=rec.fallback_title))
            category, reason = classify_paper(meta, vocab)
            items.append(ClassifiedItem(
                key=rec.pmid, pmid=rec.pmid, category=category, reason=reason,
                title=meta.title or rec.fallback_title, claim_count=rec.claim_count,
            ))
        cohorts.append(_cohort(idx, bin_size, chunk, items, total_claims=sum(r.claim_count for r in chunk)))
    return cohorts


def consolidate_cohorts(cohorts: Sequence[CohortStats], *, max_bars: int = 4) -> list[CohortStats]:
    """Merge > max_bars waves into [aggregated earlier waves, last (max_bars - 1) waves]."""
    if max_bars < 2:
        raise ValueError("max_bars must be >= 2")
    if len(cohorts) <= max_bars:
        return list(cohorts)
    keep_recent = max_bars - 1
    earlier, recent = cohorts[:-keep_recent], cohorts[-keep_recent:]
    merged = CohortStats(
        wave_index=earlier[0].wave_index,
        start_rank=earlier[0].start_rank,
        end_rank=earlier[-1].end_rank,
        total=sum(c.total for c in earlier),
        core_disease=sum(c.core_disease for c in earlier),
        broad_pathway_or_model=sum(c.broad_pathway_or_model for c in earlier),
        flagged_drift=sum(c.flagged_drift for c in earlier),
        total_claims=sum(c.total_claims for c in earlier),
        start_issue=earlier[0].start_issue,
        end_issue=earlier[-1].end_issue,
        consolidated_end_wave=earlier[-1].wave_index,
        items=[item for c in earlier for item in c.items],
    )
    return [merged, *recent]


# ---------------------------------------------------------------------------
# Visualization
# ---------------------------------------------------------------------------
def _import_matplotlib() -> tuple[Any, Any]:
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.patches as mpatches
        import matplotlib.pyplot as plt
    except ImportError as exc:  # pragma: no cover - exercised only without the extra
        raise ImportError("the scope drift figure needs the docs extra: run `uv sync --extra docs`") from exc
    return mpatches, plt


def _style_panel(
    ax: Any, cohorts: Sequence[CohortStats], *, title: str, subtitle: str, threshold: float, is_corpus: bool
) -> None:
    ax.set_facecolor(PALETTE["surface"])
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
    for spine in ("left", "bottom"):
        ax.spines[spine].set_color(PALETTE["border"])
        ax.spines[spine].set_linewidth(1.1)
    ax.set_ylim(0, 114)
    ax.set_yticks([0, 20, 40, 60, 80, 100])
    ax.set_yticklabels([f"{y}%" for y in (0, 20, 40, 60, 80, 100)], color=PALETTE["muted"], fontsize=9.0,
                       fontfamily=SANS)
    ax.yaxis.grid(True, linestyle="-", linewidth=0.65, color=PALETTE["border"], alpha=0.55, zorder=0)
    ax.set_axisbelow(True)
    ax.tick_params(axis="y", length=0, pad=6)
    ax.tick_params(axis="x", length=0, pad=7)
    ax.text(0.0, 1.075, title, transform=ax.transAxes, color=PALETTE["text"], fontsize=12.0, fontweight="bold",
            ha="left", va="bottom", fontfamily=SANS)
    ax.text(0.0, 1.022, subtitle, transform=ax.transAxes, color=PALETTE["muted"], fontsize=8.9, ha="left",
            va="bottom", fontfamily=SANS)
    if not cohorts:
        ax.text(0.5, 0.5, "No cohorts available", transform=ax.transAxes, color=PALETTE["muted"], fontsize=11,
                ha="center", va="center", fontfamily=SANS)
        ax.set_xticks([])
        return

    xs = list(range(len(cohorts)))
    bar_w = 0.56 if len(cohorts) >= 4 else 0.44
    drift = [c.drift_pct for c in cohorts]
    broad = [c.broad_pct for c in cohorts]
    core = [c.core_pct for c in cohorts]
    # Flagged drift at the bottom so its height compares directly to the review threshold line
    ax.bar(xs, drift, width=bar_w, color=PALETTE["coral"], edgecolor=PALETTE["bg"], linewidth=0.9, zorder=3)
    ax.bar(xs, broad, width=bar_w, bottom=drift, color=PALETTE["slate_blue"], edgecolor=PALETTE["bg"],
           linewidth=0.9, zorder=3)
    ax.bar(xs, core, width=bar_w, bottom=[a + b for a, b in zip(drift, broad)], color=PALETTE["teal"],
           edgecolor=PALETTE["bg"], linewidth=0.9, zorder=3)
    ax.axhline(threshold, color=PALETTE["amber"], linestyle="--", linewidth=1.7, alpha=0.95, zorder=5)
    ax.set_xlim(-0.62, len(cohorts) - 0.38)
    ax.text(len(cohorts) - 0.43, threshold + 1.8, f"{threshold:g}% review threshold", color=PALETTE["amber"],
            fontsize=8.0, fontweight="bold", ha="right", va="bottom", fontfamily=SANS,
            bbox=dict(boxstyle="round,pad=0.22", facecolor=PALETTE["bg"], edgecolor=PALETTE["amber"],
                      linewidth=0.8, alpha=0.92), zorder=6)

    for x, c in zip(xs, cohorts):
        if c.drift_pct >= threshold:
            color, fc, ec = PALETTE["red"], "#2d1417", PALETTE["red"]
        elif c.drift_pct > 0:
            color, fc, ec = PALETTE["coral"], PALETTE["bg"], PALETTE["border"]
        else:
            color, fc, ec = PALETTE["green"], "#112618", PALETTE["green"]
        ax.text(x, 104.2, f"{c.drift_pct:.1f}% drift", color=color, fontsize=8.7, fontweight="bold", ha="center",
                va="bottom", fontfamily=SANS,
                bbox=dict(boxstyle="round,pad=0.25", facecolor=fc, edgecolor=ec, linewidth=0.9), zorder=7)
        if c.core_pct >= 18.0:
            ax.text(x, c.drift_pct + c.broad_pct + c.core_pct / 2.0, f"{c.core_pct:.0f}%", color=PALETTE["bg"],
                    fontsize=8.8, fontweight="bold", ha="center", va="center", fontfamily=SANS, zorder=4)
        if c.drift_pct >= 10.0:
            ax.text(x, c.drift_pct / 2.0, f"{c.flagged_drift}/{c.total}", color=PALETTE["bg"], fontsize=7.8,
                    fontweight="bold", ha="center", va="center", fontfamily=MONO, zorder=4)

    labels: list[str] = []
    for c in cohorts:
        span = f"{c.start_rank}–{c.end_rank}"
        if is_corpus:
            head = (f"Earlier cohorts (1–{c.consolidated_end_wave})" if c.consolidated_end_wave is not None
                    else f"Cohort {c.wave_index}")
            labels.append(f"{head}\n({span}, n={c.total})\n{c.total_claims:,} claims")
        else:
            head = (f"Earlier waves (1–{c.consolidated_end_wave})" if c.consolidated_end_wave is not None
                    else f"Wave {c.wave_index}")
            issues = (f"#{c.start_issue}–#{c.end_issue}" if c.start_issue is not None and c.end_issue is not None
                      else span)
            labels.append(f"{head}\n({span}, n={c.total})\n{issues}")
    ax.set_xticks(xs)
    ax.set_xticklabels(labels, color=PALETTE["subtext"], fontsize=8.4, fontfamily=SANS, linespacing=1.35)


def render_figure(
    queue_cohorts: Sequence[CohortStats],
    corpus_cohorts: Sequence[CohortStats],
    outpath: Path,
    *,
    project: str,
    disease_label: str,
    queue_prefix: str,
    threshold: float = DEFAULT_THRESHOLD,
    bin_size: int = DEFAULT_BIN_SIZE,
    as_of_date: str | None = None,
) -> None:
    """Render the 2-panel scope drift health-check PNG (deterministic for identical inputs)."""
    mpatches, plt = _import_matplotlib()
    stamp = as_of_date or datetime.now(timezone.utc).date().isoformat()
    total_q = sum(c.total for c in queue_cohorts)
    q_drift = (100.0 * sum(c.flagged_drift for c in queue_cohorts) / total_q) if total_q else 0.0
    total_c = sum(c.total for c in corpus_cohorts)
    total_claims = sum(c.total_claims for c in corpus_cohorts)
    c_drift = (100.0 * sum(c.flagged_drift for c in corpus_cohorts) / total_c) if total_c else 0.0
    plot_queue = consolidate_cohorts(queue_cohorts, max_bars=4)
    plot_corpus = consolidate_cohorts(corpus_cohorts, max_bars=4)
    core_label = f"Core {disease_label}"

    fig, (ax_left, ax_right) = plt.subplots(
        1, 2, figsize=(14.5, 6.4),
        gridspec_kw={"width_ratios": [max(len(plot_queue), 1), max(len(plot_corpus), 1)], "wspace": 0.16},
    )
    fig.patch.set_facecolor(PALETTE["bg"])
    fig.text(0.045, 0.952, f"{project} — {bin_size}-Paper Scope Drift Health Check", color=PALETTE["text"],
             fontsize=17.0, fontweight="bold", ha="left", va="top", fontfamily=SANS)
    fig.text(0.045, 0.900,
             f"As of {stamp}  ·  Queue: {total_q} unique papers ({q_drift:.1f}% flagged drift)  ·  "
             f"Accepted corpus: {total_c} papers / {total_claims:,} claims ({c_drift:.1f}% flagged drift)",
             color=PALETTE["muted"], fontsize=9.8, ha="left", va="top", fontfamily=SANS)
    handles = [
        mpatches.Patch(facecolor=PALETTE["teal"], edgecolor=PALETTE["bg"], label=core_label),
        mpatches.Patch(facecolor=PALETTE["slate_blue"], edgecolor=PALETTE["bg"], label="Broad / Model"),
        mpatches.Patch(facecolor=PALETTE["coral"], edgecolor=PALETTE["bg"], label="Flagged Drift"),
        plt.Line2D([0], [0], color=PALETTE["amber"], linestyle="--", linewidth=1.8,
                   label=f"{threshold:g}% Review Threshold"),
    ]
    fig.legend(handles=handles, loc="upper right", bbox_to_anchor=(0.975, 0.962), ncol=4, frameon=True,
               facecolor=PALETTE["surface"], edgecolor=PALETTE["border"], labelcolor=PALETTE["subtext"],
               fontsize=8.6, handlelength=1.4, columnspacing=1.1)
    fig.add_artist(plt.Line2D([0.045, 0.975], [0.858, 0.858], transform=fig.transFigure, color=PALETTE["border"],
                              linewidth=1.0))
    _style_panel(ax_left, plot_queue, title=f"A · Reading Queue Drift (per {bin_size} Queued Papers)",
                 subtitle=f"{queue_prefix} GitHub issues ordered chronologically by issue number",
                 threshold=threshold, is_corpus=False)
    ax_left.set_ylabel("Share of cohort papers (%)", color=PALETTE["subtext"], fontsize=9.5, fontweight="bold",
                       fontfamily=SANS, labelpad=8)
    _style_panel(ax_right, plot_corpus, title=f"B · Accepted Corpus Drift (per {bin_size} Processed Papers)",
                 subtitle="Distinct papers in claims/accepted/ ordered by earliest claim ID",
                 threshold=threshold, is_corpus=True)
    fig.text(
        0.045, 0.018,
        f"{core_label} (PubMed MeSH + Title/Abstract/Keywords): a core {disease_label} MeSH descriptor, or a core "
        f"{disease_label} term in the title, or in the abstract/keywords\n"
        "  (including model-system and overlap-condition papers).  ·  Broad / Model = adjacent overlap "
        f"biology without explicit {disease_label} signal\n"
        f"  ·  Flagged Drift = sporadic cancer cohort or no {disease_label} signal  ·  "
        f"≥{threshold:g}% triggers a human scope audit.",
        color=PALETTE["muted"], fontsize=7.6, ha="left", va="bottom", linespacing=1.36, fontfamily=SANS,
    )
    fig.subplots_adjust(left=0.065, right=0.975, top=0.765, bottom=0.205)
    outpath = Path(outpath)
    outpath.parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(outpath, dpi=180, bbox_inches="tight", pad_inches=0.22, facecolor=fig.get_facecolor(),
                metadata={"Software": project})
    plt.close(fig)


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------
def cohort_to_dict(c: CohortStats) -> dict[str, Any]:
    return {
        "wave_index": c.wave_index,
        "start_rank": c.start_rank,
        "end_rank": c.end_rank,
        "total": c.total,
        "core_disease": c.core_disease,
        "broad_pathway_or_model": c.broad_pathway_or_model,
        "flagged_drift": c.flagged_drift,
        "core_pct": round(c.core_pct, 2),
        "broad_pct": round(c.broad_pct, 2),
        "drift_pct": round(c.drift_pct, 2),
        "total_claims": c.total_claims,
        "start_issue": c.start_issue,
        "end_issue": c.end_issue,
    }


def collect_flagged_open_issues(queue_cohorts: Sequence[CohortStats]) -> list[dict[str, Any]]:
    """Currently OPEN reading-queue issues classified as `flagged_drift`."""
    return [
        {"issue_number": it.issue_number, "wave": c.wave_index, "pmid": it.pmid, "reason": it.reason,
         "title": it.title}
        for c in queue_cohorts
        for it in c.items
        if it.category == "flagged_drift" and it.state == "OPEN"
    ]


def generate_scope_drift_figure(
    repo_root: Path,
    cfg: Any,
    *,
    output: Path | None = None,
    fetch: bool = True,
    issues: Sequence[Mapping[str, Any]] | None = None,
    metadata: Mapping[str, PaperMeta] | None = None,
    git_ref: str | None = None,
    json_out: Path | None = None,
    as_of_date: str | None = None,
) -> dict[str, Any]:
    """Build docs/scope_drift.png from the reading queue (GitHub) and the accepted corpus.

    Network access (`gh issue list`, NCBI efetch) is skipped when `issues` / `metadata` are given;
    with `fetch=False` and no injected data the figure is skipped (`--no-fetch`).
    """
    root = Path(repo_root)
    if not fetch and (issues is None or metadata is None):
        return {"skipped": True, "reason": "no_fetch"}
    sd = cfg.disease.scope_drift
    bin_size = int(sd.bin_size or DEFAULT_BIN_SIZE)
    threshold = float(sd.threshold_pct if sd.threshold_pct is not None else DEFAULT_THRESHOLD)
    prefix = queue_title_prefix(cfg)
    vocab = ScopeVocabulary.from_config(cfg)

    queue = (parse_queue_issues(issues, prefix) if issues is not None
             else load_queue_issues(prefix, repo=cfg.project.github_repo or None))
    corpus = load_accepted_corpus(root, git_ref=git_ref)
    if metadata is None:
        pmids = {*(r.pmid for r in queue if r.pmid), *(r.pmid for r in corpus)}
        metadata = fetch_pubmed_metadata(sorted(pmids, key=int), tool=cfg.project.slug, email=cfg.project.pi_email)

    q_cohorts = summarize_queue_cohorts(queue, metadata, vocab, bin_size=bin_size)
    c_cohorts = summarize_corpus_cohorts(corpus, metadata, vocab, bin_size=bin_size)
    outpath = Path(output) if output else root / SCOPE_DRIFT_PNG
    render_figure(q_cohorts, c_cohorts, outpath, project=cfg.project.slug, disease_label=cfg.disease.short_name,
                  queue_prefix=prefix, threshold=threshold, bin_size=bin_size, as_of_date=as_of_date)

    alerts = [f"queue wave {c.wave_index}" for c in q_cohorts if c.drift_pct >= threshold]
    alerts += [f"corpus cohort {c.wave_index}" for c in c_cohorts if c.drift_pct >= threshold]
    summary: dict[str, Any] = {
        "output": str(outpath),
        "bin_size": bin_size,
        "threshold_pct": threshold,
        "queue_total_papers": len(queue),
        "corpus_total_papers": len(corpus),
        "corpus_total_claims": sum(r.claim_count for r in corpus),
        "queue_cohorts": [cohort_to_dict(c) for c in q_cohorts],
        "corpus_cohorts": [cohort_to_dict(c) for c in c_cohorts],
        "alerts": alerts,
        "flagged_open_issues": collect_flagged_open_issues(q_cohorts),
    }
    if json_out:
        payload = {
            "as_of_date": as_of_date or datetime.now(timezone.utc).date().isoformat(),
            **summary,
            "flagged_corpus_papers": [asdict(it) for c in c_cohorts for it in c.items if it.category == "flagged_drift"],
        }
        Path(json_out).parent.mkdir(parents=True, exist_ok=True)
        Path(json_out).write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        summary["json_out"] = str(json_out)
    return summary
