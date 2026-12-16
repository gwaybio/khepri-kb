#!/usr/bin/env python3
"""Check that every cited_pmids entry in claims/ resolves in PubMed.

Separate from claim_validator.py because it needs the network. Only claims that carry
cited_pmids (source_tier secondary) are looked at; with none, it exits 0 without any request.

Usage:
  uv run python scientific-governance/claim-validation-harness/check_cited_pmids.py
      [--claims-dir DIR]     default: claims/ (all of pending/, accepted/, rejected/)
Environment: NCBI_API_KEY (optional, raises the rate limit), NCBI_EMAIL (optional, sent to NCBI).
Exit: 0 every PMID resolves (or none cited), 1 an entry is malformed or does not resolve,
      2 could not run (network or NCBI error); never reported as OK.
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ESUMMARY = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi"
PMID_RE = re.compile(r"PMID:[0-9]{6,8}")   # used with fullmatch: "$" would accept a trailing newline
BATCH = 100


class CannotRun(Exception):
    """NCBI could not be reached or answered something unusable."""


def collect(claims_dir):
    """Return ({bare PMID: [file names that cite it]}, [problem strings]) for every claim file."""
    cited, problems = {}, []
    for f in sorted(Path(claims_dir).glob("*/*.json")):
        try:
            claim = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            problems.append(f"{f.name}: cannot read ({e})")
            continue
        entries = claim.get("cited_pmids")
        if entries is None:
            continue
        if not isinstance(entries, list):
            problems.append(f"{f.name}: cited_pmids is not a list")
            continue
        for e in entries:
            if not isinstance(e, str) or not PMID_RE.fullmatch(e):
                problems.append(f"{f.name}: cited_pmids entry {e!r} is not PMID: plus 6-8 digits")
            else:
                cited.setdefault(e.split(":", 1)[1], []).append(f.name)   # PubMed is asked for the bare number
    return cited, problems


def fetch_summaries(pmids):
    """One esummary request for `pmids` (a list of strings) -> parsed JSON. Retries 429/5xx."""
    params = {"db": "pubmed", "id": ",".join(pmids), "retmode": "json", "tool": "khepri-kb"}
    if os.environ.get("NCBI_API_KEY"):
        params["api_key"] = os.environ["NCBI_API_KEY"]
    if os.environ.get("NCBI_EMAIL"):
        params["email"] = os.environ["NCBI_EMAIL"]
    url = ESUMMARY + "?" + urllib.parse.urlencode(params)
    last = None
    for attempt in range(4):
        try:
            with urllib.request.urlopen(url, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            last = e
            if e.code not in (429, 500, 502, 503, 504):
                break
        except (urllib.error.URLError, TimeoutError, ValueError) as e:
            last = e
        time.sleep(1 + attempt * 2)
    raise CannotRun(f"{type(last).__name__}: {last}")


def unresolved(pmids, fetch=fetch_summaries):
    """Return the PMIDs in `pmids` that PubMed does not know. Raises CannotRun on a bad answer."""
    missing = []
    pmids = sorted(pmids)
    for i in range(0, len(pmids), BATCH):
        chunk = pmids[i:i + BATCH]
        data = fetch(chunk)
        result = data.get("result") if isinstance(data, dict) else None
        if not isinstance(result, dict):
            raise CannotRun(f"unexpected NCBI answer: {str(data)[:200]}")
        for p in chunk:
            entry = result.get(p)
            if not isinstance(entry, dict) or "error" in entry or entry.get("uid") != p:
                missing.append(p)
    return missing


def main(argv=None, fetch=fetch_summaries):
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("--claims-dir", type=Path, default=REPO / "claims")
    args = ap.parse_args(argv)

    if not args.claims_dir.is_dir():
        print(f"ERROR: {args.claims_dir} is not a directory", file=sys.stderr)
        print("cited_pmids check: could not run")
        return 2
    cited, problems = collect(args.claims_dir)
    if cited:
        try:
            missing = unresolved(cited, fetch)
        except CannotRun as e:
            print(f"ERROR: could not query PubMed: {e}", file=sys.stderr)
            print("cited_pmids check: could not run")
            return 2
        for p in missing:
            problems.append(f"PMID {p} does not resolve in PubMed (cited by {', '.join(cited[p])})")
    for p in problems:
        print(f"  FAIL  {p}")
    if problems:
        print(f"cited_pmids check: {len(problems)} problem(s), {len(cited)} distinct PMIDs checked")
        return 1
    print(f"cited_pmids check: OK, {len(cited)} distinct PMIDs resolve" if cited
          else "cited_pmids check: OK, no claim cites a PMID")
    return 0


if __name__ == "__main__":
    sys.exit(main())
