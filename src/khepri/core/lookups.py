"""PubMed/DOI verification and literature lookup utilities for Khepri-KB."""
from __future__ import annotations

import json
import re
import time
import urllib.request
from typing import Any
from urllib.parse import quote

ENTREZ_BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"


def normalize_pmid(raw: str | int | None) -> str:
    """Strip optional 'PMID:' prefix and whitespace, returning digits only (or empty string)."""
    if raw is None:
        return ""
    s = str(raw).strip()
    if s.upper().startswith("PMID:"):
        s = s[5:].strip()
    return s if s.isdigit() else ""


def _http_get_json(url: str, *, tool: str = "khepri-kb", email: str = "khepri-kb@example.org") -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": f"{tool} ({email})",
        },
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.load(resp)


def verify_pmid(
    pmid: str | int,
    *,
    tool: str = "khepri-kb",
    email: str = "khepri-kb@example.org",
) -> dict[str, Any]:
    """Fetch canonical PubMed metadata for a PMID via NCBI E-utilities esummary."""
    clean = normalize_pmid(pmid)
    if not clean:
        return {"error": f"Invalid PMID: {pmid!r}"}

    url = (
        f"{ENTREZ_BASE}/esummary.fcgi?db=pubmed&id={clean}&retmode=json"
        f"&tool={quote(tool)}&email={quote(email)}"
    )
    try:
        data = _http_get_json(url, tool=tool, email=email)
    except Exception as exc:
        return {"error": f"PubMed lookup failed for PMID {clean}: {exc}"}

    rec = (data.get("result") or {}).get(clean) or {}
    if not rec or rec.get("error"):
        return {"error": f"PMID {clean} not found in PubMed"}

    article_ids = rec.get("articleids") or []
    doi = next((x.get("value") for x in article_ids if x.get("idtype") == "doi"), None)
    pmcid = next((x.get("value") for x in article_ids if x.get("idtype") == "pmc"), None)
    if pmcid and not str(pmcid).upper().startswith("PMC"):
        # Handle occasional bare numeric or pmcid: prefixes cleanly
        m = re.search(r"(PMC\d+)", str(pmcid), re.IGNORECASE)
        pmcid = m.group(1).upper() if m else None

    pubdate = str(rec.get("pubdate") or "")
    ym = re.match(r"^(\d{4})", pubdate)
    year = ym.group(1) if ym else ""

    return {
        "pmid": clean,
        "title": str(rec.get("title") or "").strip(),
        "journal": str(rec.get("source") or "").strip(),
        "year": year,
        "authors": [a["name"] for a in (rec.get("authors") or [])[:3] if isinstance(a, dict) and a.get("name")],
        "doi": doi,
        "pmcid": pmcid,
        "open_access": pmcid is not None,
    }


def search_pmid(
    query: str,
    *,
    max_results: int = 5,
    tool: str = "khepri-kb",
    email: str = "khepri-kb@example.org",
    delay: float = 0.35,
) -> list[dict[str, Any]]:
    """Search PubMed and return verified metadata for the top matches."""
    url = (
        f"{ENTREZ_BASE}/esearch.fcgi?db=pubmed&term={quote(query)}"
        f"&retmax={max_results}&retmode=json&tool={quote(tool)}&email={quote(email)}"
    )
    data = _http_get_json(url, tool=tool, email=email)
    pmids = (data.get("esearchresult") or {}).get("idlist") or []
    results: list[dict[str, Any]] = []
    for idx, pmid in enumerate(pmids):
        if idx > 0 and delay > 0:
            time.sleep(delay)
        results.append(verify_pmid(pmid, tool=tool, email=email))
    return results
