"""Resolve the standard identifiers a claim carries and return each source's label.

The grounder (and the verifier) compare the returned label with the paper's words:

  organism_id   NCBI Taxonomy   NCBITaxon:9606   (NCBI E-utilities)
  cell_line_id  Cellosaurus     CVCL_0030        (Cellosaurus API)
  cell_type_id  Cell Ontology   CL:0000540       (EBI OLS4)
  tissue_id     UBERON          UBERON:0000955   (EBI OLS4)
  assay_id      OBI             OBI:0000070      (EBI OLS4)
  genotype_id   MGI allele      MGI:1857712      (Alliance of Genome Resources)
  evidence_type ECO             ECO:0000180      (EBI OLS4; label must equal claim_contract.yaml evidence_types)

    uv run khepri lookup-ids organism_id NCBITaxon:9606
    uv run khepri lookup-ids --claim claims/pending/pending_1234abcd.json

Exit: 0 every identifier resolves (and each ECO label matches), 1 one does not, 2 could not run (network).
No request is made for a claim that carries none of these identifiers.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

CONTRACT_REL = Path("scientific-governance") / "scientific-claim-rules" / "claim_contract.yaml"
OLS = "https://www.ebi.ac.uk/ols4/api/ontologies/{onto}/terms?iri={iri}"
ESUMMARY = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?db=taxonomy&retmode=json&tool=khepri-kb&id={id}"
CELLOSAURUS = "https://api.cellosaurus.org/cell-line/{id}?format=json"
ALLIANCE = "https://www.alliancegenome.org/api/allele/{id}"

# claim field -> (pattern the claim schema also enforces, the ontology OLS knows it by or None)
FIELDS: dict[str, tuple[re.Pattern[str], str | None]] = {
    "organism_id": (re.compile(r"NCBITaxon:([0-9]+)"), None),
    "cell_line_id": (re.compile(r"(CVCL_[A-Z0-9]+)"), None),
    "cell_type_id": (re.compile(r"CL:([0-9]+)"), "cl"),
    "tissue_id": (re.compile(r"UBERON:([0-9]+)"), "uberon"),
    "assay_id": (re.compile(r"OBI:([0-9]+)"), "obi"),
    "genotype_id": (re.compile(r"(MGI:[0-9]+)"), None),
    "evidence_type": (re.compile(r"ECO:([0-9]+)"), "eco"),
}

Fetch = Callable[[str], Any]


class NotFound(Exception):
    """The identifier is well formed but the source does not know it."""


class CannotRun(Exception):
    """The source could not be reached or answered something unusable."""


def fetch_json(url: str) -> Any:
    """GET url -> parsed JSON. A 400/404 is NotFound; other failures retry and then CannotRun."""
    last: Exception | None = None
    for attempt in range(4):
        try:
            with urllib.request.urlopen(url, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code in (400, 404):
                raise NotFound(f"HTTP {e.code} for {url}") from e
            last = e
            if e.code not in (429, 500, 502, 503, 504):
                break
        except (urllib.error.URLError, TimeoutError, ValueError) as e:
            last = e
        time.sleep(1 + attempt * 2)
    raise CannotRun(f"{type(last).__name__}: {last}")


def _label(value: Any, what: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CannotRun(f"unexpected answer for {what}")
    return value


def lookup(field: str, identifier: str, fetch: Fetch = fetch_json) -> str:
    """The label the source gives for ``identifier`` (a value of claim field ``field``).

    Raises ValueError for a malformed identifier, NotFound for an unknown one, CannotRun when the source fails.
    """
    if field not in FIELDS:
        raise ValueError(f"unknown identifier field {field!r} (known: {sorted(FIELDS)})")
    pattern, onto = FIELDS[field]
    m = pattern.fullmatch(identifier) if isinstance(identifier, str) else None
    if not m:
        raise ValueError(f"{field} {identifier!r} is malformed")
    key = m.group(1)
    if onto:
        iri = urllib.parse.quote(f"http://purl.obolibrary.org/obo/{identifier.replace(':', '_')}", safe="")
        terms = ((fetch(OLS.format(onto=onto, iri=iri)) or {}).get("_embedded") or {}).get("terms") or []
        hits = [t for t in terms if isinstance(t, dict) and t.get("obo_id") == identifier]
        if not hits:
            raise NotFound(f"{identifier} is not in {onto.upper()}")
        if hits[0].get("is_obsolete"):
            raise NotFound(f"{identifier} is an obsolete {onto.upper()} term")
        return _label(hits[0].get("label"), identifier)
    if field == "organism_id":
        entry = ((fetch(ESUMMARY.format(id=key)) or {}).get("result") or {}).get(key)
        if not isinstance(entry, dict) or "error" in entry or str(entry.get("taxid")) != key:
            raise NotFound(f"{identifier} is not in NCBI Taxonomy")
        return _label(entry.get("scientificname"), identifier)
    if field == "cell_line_id":
        data = fetch(CELLOSAURUS.format(id=key))
        for line in ((data or {}).get("Cellosaurus") or {}).get("cell-line-list") or []:
            if any(a.get("value") == key for a in line.get("accession-list") or []):
                names = [n["value"] for n in line.get("name-list") or [] if n.get("type") == "identifier"]
                return _label(names[0] if names else None, identifier)
        raise NotFound(f"{identifier} is not in Cellosaurus")
    allele = ((fetch(ALLIANCE.format(id=identifier)) or {}).get("allele")) or {}
    if allele.get("primaryExternalId") != identifier:
        raise NotFound(f"{identifier} is not an allele known to the Alliance of Genome Resources")
    return _label((allele.get("alleleSymbol") or {}).get("formatText"), identifier)


def contract_labels(repo_root: Path) -> dict[str, str]:
    import yaml

    path = repo_root / CONTRACT_REL
    return (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("evidence_types") or {}


def check_claim(
    claim: dict[str, Any],
    fetch: Fetch = fetch_json,
    labels: dict[str, str] | None = None,
    repo_root: Path | None = None,
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """([(field, identifier, label)], [problems]) for every identifier the claim carries.

    A problem is an identifier that is malformed or unknown, or an evidence_type whose ECO label is not
    the exact label in claim_contract.yaml. Whether a label matches the paper's words is for the grounder
    and verifier to judge, with the label this returns.
    """
    found: list[tuple[str, str, str]] = []
    problems: list[str] = []
    for field in FIELDS:
        value = claim.get(field)
        if value in (None, ""):
            continue
        try:
            label = lookup(field, value, fetch)
        except (ValueError, NotFound) as e:
            problems.append(f"{field}: {e}")
            continue
        found.append((field, value, label))
        if field == "evidence_type":
            if labels is None:
                labels = contract_labels(repo_root or Path.cwd())
            expected = labels.get(value)
            if expected != label:
                problems.append(f"evidence_type: {value} is labelled {label!r} by ECO, the contract has {expected!r}")
    return found, problems


def main(argv: list[str] | None = None, fetch: Fetch = fetch_json, repo_root: Path | None = None) -> int:
    ap = argparse.ArgumentParser(prog="khepri lookup-ids", description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("field", nargs="?", choices=sorted(FIELDS))
    ap.add_argument("identifier", nargs="?")
    ap.add_argument("--claim", type=Path, help="a claim file: every identifier in it is checked")
    args = ap.parse_args(argv)
    try:
        if args.claim:
            claim = json.loads(args.claim.read_text(encoding="utf-8"))
            found, problems = check_claim(claim, fetch, repo_root=repo_root)
        elif args.field and args.identifier:
            found, problems = [], []
            try:
                found.append((args.field, args.identifier, lookup(args.field, args.identifier, fetch)))
            except (ValueError, NotFound) as e:
                problems.append(f"{args.field}: {e}")
        else:
            ap.error("give FIELD IDENTIFIER or --claim FILE")
    except CannotRun as e:
        print(f"ERROR: could not run: {e}", file=sys.stderr)
        return 2
    for field, identifier, label in found:
        print(f"  OK    {field} {identifier} = {label}")
    for p in problems:
        print(f"  FAIL  {p}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
