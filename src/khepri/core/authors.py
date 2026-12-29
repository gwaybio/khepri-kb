#!/usr/bin/env python3
"""Sync paper authorship metadata from OpenAlex for accepted disease claims.

Zero-LLM, deterministic pipeline:
  1. Scans claims/accepted/C*.json for unique PMIDs.
  2. Queries OpenAlex Works API in polite batches of 50 PMIDs (incremental by default).
  3. Writes compact, sorted, git-diffable JSONL files:
       - literature/institutions.jsonl  (sorted by id)
       - literature/authors.jsonl       (sorted by author_id)
       - literature/paper_authors.jsonl (sorted by pmid)
  4. Applies human-curated overrides from literature/author_overrides.yaml.
  5. Prints a pilot coverage & top-25 disease author audit report.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import sys
import time
import unicodedata
from typing import Any
import urllib.error
import urllib.parse
import urllib.request

import yaml

from khepri.config import find_repo_root
REPO_ROOT = Path.cwd()
DEFAULT_CLAIMS_DIR = REPO_ROOT / "claims" / "accepted"
DEFAULT_ASSERTIONS_DIR = REPO_ROOT / "assertions" / "accepted"
DEFAULT_LITERATURE_DIR = REPO_ROOT / "literature"
DEFAULT_INSTITUTIONS = DEFAULT_LITERATURE_DIR / "institutions.jsonl"
DEFAULT_AUTHORS = DEFAULT_LITERATURE_DIR / "authors.jsonl"
DEFAULT_PAPER_AUTHORS = DEFAULT_LITERATURE_DIR / "paper_authors.jsonl"
DEFAULT_OVERRIDES = DEFAULT_LITERATURE_DIR / "author_overrides.yaml"

OPENALEX_BASE_URL = "https://api.openalex.org/works"
OPENALEX_MAILTO = "khepri-kb@waylab.science"
OPENALEX_SELECT = "id,doi,ids,publication_year,authorships"
BATCH_SIZE = 50
BATCH_DELAY_SECONDS = 0.15
MAX_RETRIES = 5
REQUEST_TIMEOUT_SECONDS = 30

PMID_RE = re.compile(r"^(?:PMID:)?\s*(\d+)\s*$", re.IGNORECASE)
ORCID_RE = re.compile(r"(\d{4}-\d{4}-\d{4}-\d{3}[\dX])", re.IGNORECASE)
OPENALEX_ID_RE = re.compile(r"([AWI]\d+)$", re.IGNORECASE)
URL_PMID_RE = re.compile(r"(\d+)/?$")

CONFIDENCE_RANK = {
    "pubmed_unverified": 0,
    "openalex": 1,
    "orcid": 2,
}

NAME_SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "md", "phd", "dr", "mph", "msc", "bsc"}


def normalize_pmid(raw: Any) -> str | None:
    """Return numeric PMID digits string, or None if invalid/empty."""
    if raw is None:
        return None
    match = PMID_RE.match(str(raw))
    if not match:
        return None
    digits = match.group(1).lstrip("0")
    return digits if digits else None


def normalize_orcid(raw: Any) -> str | None:
    """Extract canonical 0000-0000-0000-000X ORCID string or None."""
    if not raw:
        return None
    match = ORCID_RE.search(str(raw))
    if not match:
        return None
    return match.group(1).upper()


def extract_openalex_short_id(raw: Any) -> str | None:
    """Extract short OpenAlex ID (e.g. W123, A456, I789) from URL or ID string."""
    if not raw:
        return None
    text = str(raw).strip().rstrip("/")
    match = OPENALEX_ID_RE.search(text)
    if not match:
        return None
    return match.group(1).upper()


def normalize_doi(raw: Any) -> str | None:
    """Strip https://doi.org/ or DOI: prefix from a DOI string."""
    if not raw:
        return None
    text = str(raw).strip()
    for prefix in ("https://doi.org/", "http://doi.org/", "DOI:", "doi:"):
        if text.lower().startswith(prefix.lower()):
            text = text[len(prefix) :].strip()
    return text or None


def normalize_ror_url(raw: Any) -> str | None:
    """Normalize a ROR identifier to canonical https://ror.org/<id> URL, or None."""
    if not raw:
        return None
    text = str(raw).strip().rstrip("/")
    if not text:
        return None
    if text.lower().startswith("https://ror.org/"):
        return "https://ror.org/" + text[len("https://ror.org/") :]
    if text.lower().startswith("http://ror.org/"):
        return "https://ror.org/" + text[len("http://ror.org/") :]
    if text.lower().startswith("ror:"):
        return "https://ror.org/" + text[4:].strip()
    return "https://ror.org/" + text


def ascii_slug(text: str) -> str:
    """Convert text to lowercase ASCII alphanumeric slug for fallback IDs."""
    normalized = unicodedata.normalize("NFKD", text)
    ascii_only = normalized.encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "_", ascii_only).strip("_")
    return slug or "unknown"


def scan_accepted_claims(
    claims_dir: Path,
) -> tuple[list[str], dict[str, str], dict[str, list[str]]]:
    """Scan accepted claim JSONs for unique PMIDs and claim<->PMID mappings.

    Returns:
      - sorted unique PMID digit strings (numeric order)
      - claim_to_pmid: {claim_id: "PMID:<digits>"}
      - pmid_to_claims: {"PMID:<digits>": [claim_id, ...]}
    """
    claim_to_pmid: dict[str, str] = {}
    pmid_to_claims: dict[str, list[str]] = defaultdict(list)
    unique_digits: set[str] = set()

    if not claims_dir.exists():
        return [], claim_to_pmid, dict(pmid_to_claims)

    for path in sorted(claims_dir.glob("C*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"[warn] Skipping unreadable claim {path}: {exc}", file=sys.stderr)
            continue

        claim_id = data.get("claim_id") or path.stem
        digits = normalize_pmid(data.get("source_pmid"))
        if not digits:
            continue
        pmid_key = f"PMID:{digits}"
        unique_digits.add(digits)
        claim_to_pmid[claim_id] = pmid_key
        pmid_to_claims[pmid_key].append(claim_id)

    sorted_digits = sorted(unique_digits, key=int)
    return sorted_digits, claim_to_pmid, {k: sorted(v) for k, v in pmid_to_claims.items()}


def scan_accepted_assertions(assertions_dir: Path) -> dict[str, list[str]]:
    """Scan assertions/accepted/*/*.json and return {assertion_id: [cited_claim_ids]}."""
    assertion_to_claims: dict[str, list[str]] = {}
    if not assertions_dir.exists():
        return assertion_to_claims

    for path in sorted(assertions_dir.glob("*/*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"[warn] Skipping unreadable assertion {path}: {exc}", file=sys.stderr)
            continue

        assertion_id = data.get("assertion_id") or path.stem
        argument = data.get("argument") or []
        cited: list[str] = []
        for item in argument:
            if isinstance(item, dict) and item.get("claim_id"):
                cited.append(str(item["claim_id"]))
        assertion_to_claims[assertion_id] = sorted(set(cited))

    return assertion_to_claims


def load_overrides(overrides_path: Path) -> dict[str, Any]:
    """Load literature/author_overrides.yaml if present."""
    default = {"merge": {}, "rename": {}, "opt_out": []}
    if not overrides_path.exists():
        return default
    raw = yaml.safe_load(overrides_path.read_text(encoding="utf-8")) or {}
    return {
        "merge": dict(raw.get("merge") or {}),
        "rename": dict(raw.get("rename") or {}),
        "opt_out": list(raw.get("opt_out") or []),
    }


def read_jsonl_map(path: Path, key_field: str) -> dict[str, dict[str, Any]]:
    """Read a JSONL file into a dict keyed by key_field."""
    records: dict[str, dict[str, Any]] = {}
    if not path.exists():
        return records
    with path.open("r", encoding="utf-8") as fh:
        for line_no, raw_line in enumerate(fh, start=1):
            line = raw_line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError as exc:
                print(f"[warn] Skipping invalid JSONL line {path}:{line_no}: {exc}", file=sys.stderr)
                continue
            key = obj.get(key_field)
            if key:
                records[str(key)] = obj
    return records


def write_sorted_jsonl(path: Path, records: dict[str, dict[str, Any]]) -> None:
    """Write compact, deterministically sorted JSONL (one JSON object per line)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        json.dumps(records[key], separators=(",", ":"), sort_keys=True, ensure_ascii=False)
        for key in sorted(records.keys())
    ]
    content = ("\n".join(lines) + "\n") if lines else ""
    path.write_text(content, encoding="utf-8")


def compact_institution_record(inst_id: str, name: str | None, country: str | None) -> dict[str, Any]:
    """Build compact institution JSONL object omitting null optional fields."""
    rec: dict[str, Any] = {"id": inst_id}
    if name:
        rec["name"] = name
    if country:
        rec["country"] = country
    return rec


def compact_author_record(author_id: str, rec: dict[str, Any]) -> dict[str, Any]:
    """Build compact author JSONL object omitting null/empty optional fields."""
    out: dict[str, Any] = {
        "author_id": author_id,
        "display_name": rec.get("display_name") or "Unknown",
        "confidence": rec.get("confidence") or "pubmed_unverified",
    }
    if rec.get("orcid"):
        out["orcid"] = rec["orcid"]
    if rec.get("openalex_id"):
        out["openalex_id"] = rec["openalex_id"]
    aliases = sorted({a for a in (rec.get("aliases") or []) if a})
    if aliases:
        out["aliases"] = aliases
    aff_ids = [aid for aid in (rec.get("affiliation_ids") or []) if aid]
    if aff_ids:
        out["affiliation_ids"] = aff_ids
    if rec.get("opt_out"):
        out["opt_out"] = True
    return out


def compact_paper_record(pmid_key: str, rec: dict[str, Any]) -> dict[str, Any]:
    """Build compact paper_authors JSONL object omitting null optional fields."""
    out: dict[str, Any] = {
        "pmid": pmid_key,
        "source": rec.get("source") or "openalex",
        "authors": rec.get("authors") or [],
    }
    if rec.get("openalex_work_id"):
        out["openalex_work_id"] = rec["openalex_work_id"]
    if rec.get("doi"):
        out["doi"] = rec["doi"]
    if rec.get("year") is not None:
        out["year"] = rec["year"]
    return out


def fetch_openalex_batch(
    pmid_batch: list[str],
    mailto: str = OPENALEX_MAILTO,
    max_retries: int = MAX_RETRIES,
    timeout: int = REQUEST_TIMEOUT_SECONDS,
) -> list[dict[str, Any]]:
    """Fetch a batch of up to 50 PMIDs from OpenAlex Works API with exponential backoff."""
    if not pmid_batch:
        return []

    params = urllib.parse.urlencode(
        {
            "filter": "pmid:" + "|".join(pmid_batch),
            "per-page": str(BATCH_SIZE),
            "select": OPENALEX_SELECT,
            "mailto": mailto,
        },
        safe=":|,",
    )
    url = f"{OPENALEX_BASE_URL}?{params}"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": f"khepri-kb/0.1 (mailto:{mailto})",
            "Accept": "application/json",
        },
    )

    last_err: Exception | None = None
    for attempt in range(max_retries):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
                return list(payload.get("results") or [])
        except urllib.error.HTTPError as exc:
            last_err = exc
            if exc.code in (429, 500, 502, 503, 504):
                retry_after = exc.headers.get("Retry-After") if exc.headers else None
                if retry_after and retry_after.isdigit():
                    delay = float(retry_after)
                else:
                    delay = min(30.0, 1.0 * (2**attempt))
                print(
                    f"[warn] OpenAlex HTTP {exc.code}; retrying in {delay:.1f}s "
                    f"(attempt {attempt + 1}/{max_retries})",
                    file=sys.stderr,
                )
                time.sleep(delay)
                continue
            raise
        except (urllib.error.URLError, TimeoutError) as exc:
            last_err = exc
            delay = min(30.0, 1.0 * (2**attempt))
            print(
                f"[warn] OpenAlex network error ({exc}); retrying in {delay:.1f}s "
                f"(attempt {attempt + 1}/{max_retries})",
                file=sys.stderr,
            )
            time.sleep(delay)

    raise RuntimeError(f"OpenAlex batch fetch failed after {max_retries} attempts: {last_err}")


def parse_openalex_work(
    work: dict[str, Any],
) -> tuple[
    str | None,
    dict[str, Any] | None,
    dict[str, dict[str, Any]],
    dict[str, dict[str, Any]],
]:
    """Parse a single OpenAlex work dict into paper_authors, author, and institution records.

    Returns:
      - pmid_key (e.g. "PMID:2116237") or None if work has no valid PMID
      - paper_entry dict for paper_authors.jsonl
      - author_records dict {author_id: author_info_from_this_work}
      - institution_records dict {inst_id: institution_info}
    """
    ids_obj = work.get("ids") or {}
    raw_pmid = ids_obj.get("pmid")
    if not raw_pmid:
        return None, None, {}, {}
    pmid_match = URL_PMID_RE.search(str(raw_pmid).strip())
    if not pmid_match:
        return None, None, {}, {}
    digits = normalize_pmid(pmid_match.group(1))
    if not digits:
        return None, None, {}, {}

    pmid_key = f"PMID:{digits}"
    work_id = extract_openalex_short_id(work.get("id"))
    doi = normalize_doi(work.get("doi") or ids_obj.get("doi"))
    year = work.get("publication_year")

    authorships = work.get("authorships") or []
    total_authors = len(authorships)
    parsed_authors: list[dict[str, Any]] = []
    author_records: dict[str, dict[str, Any]] = {}
    institution_records: dict[str, dict[str, Any]] = {}

    for idx, authorship in enumerate(authorships, start=1):
        author_obj = authorship.get("author") or {}
        raw_name = (authorship.get("raw_author_name") or "").strip()
        display_name = (author_obj.get("display_name") or raw_name or "Unknown").strip()
        orcid = normalize_orcid(author_obj.get("orcid"))
        oa_id = extract_openalex_short_id(author_obj.get("id"))

        if orcid:
            author_id = f"ORCID:{orcid}"
            confidence = "orcid"
        elif oa_id:
            author_id = f"OA:{oa_id}"
            confidence = "openalex"
        else:
            author_id = f"PM:{ascii_slug(display_name)}"
            confidence = "pubmed_unverified"

        position = authorship.get("author_position")
        if position not in ("first", "middle", "last"):
            if idx == 1:
                position = "first"
            elif idx == total_authors and total_authors > 1:
                position = "last"
            else:
                position = "middle"

        inst_ids: list[str] = []
        seen_inst_ids: set[str] = set()
        for inst in authorship.get("institutions") or []:
            if not isinstance(inst, dict):
                continue
            ror_url = normalize_ror_url(inst.get("ror"))
            oa_inst_id = extract_openalex_short_id(inst.get("id"))
            inst_name = (inst.get("display_name") or "").strip() or None
            country = (inst.get("country_code") or "").strip().upper() or None

            if ror_url:
                inst_id = ror_url
            elif oa_inst_id:
                inst_id = oa_inst_id
            elif inst_name:
                inst_id = f"NAME:{ascii_slug(inst_name)}"
            else:
                continue

            if inst_id not in seen_inst_ids:
                seen_inst_ids.add(inst_id)
                inst_ids.append(inst_id)

            if inst_id not in institution_records:
                institution_records[inst_id] = compact_institution_record(
                    inst_id, inst_name, country
                )
            else:
                existing_inst = institution_records[inst_id]
                if not existing_inst.get("name") and inst_name:
                    existing_inst["name"] = inst_name
                if not existing_inst.get("country") and country:
                    existing_inst["country"] = country

        parsed_authors.append(
            {
                "author_id": author_id,
                "order": idx,
                "position": position,
                "is_corresponding": bool(authorship.get("is_corresponding", False)),
                "institution_ids": inst_ids,
            }
        )

        aliases = {name for name in (display_name, raw_name) if name}
        if author_id not in author_records:
            author_records[author_id] = compact_author_record(
                author_id,
                {
                    "display_name": display_name,
                    "orcid": orcid,
                    "openalex_id": oa_id,
                    "aliases": sorted(aliases),
                    "affiliation_ids": list(inst_ids),
                    "confidence": confidence,
                },
            )
        else:
            existing = author_records[author_id]
            existing["aliases"] = sorted(set(existing.get("aliases") or []) | aliases)
            if not existing.get("orcid") and orcid:
                existing["orcid"] = orcid
            if not existing.get("openalex_id") and oa_id:
                existing["openalex_id"] = oa_id
            if CONFIDENCE_RANK[confidence] > CONFIDENCE_RANK.get(existing["confidence"], 0):
                existing["confidence"] = confidence
            merged_affs = list(existing.get("affiliation_ids") or [])
            for iid in inst_ids:
                if iid not in merged_affs:
                    merged_affs.append(iid)
            if merged_affs:
                existing["affiliation_ids"] = merged_affs

    paper_entry = compact_paper_record(
        pmid_key,
        {
            "openalex_work_id": work_id,
            "doi": doi,
            "year": year,
            "source": "openalex",
            "authors": parsed_authors,
        },
    )
    return pmid_key, paper_entry, author_records, institution_records


def merge_institution_record(
    target: dict[str, Any], incoming: dict[str, Any]
) -> dict[str, Any]:
    """Deterministically merge an incoming institution record into target."""
    return compact_institution_record(
        inst_id=target["id"],
        name=target.get("name") or incoming.get("name"),
        country=target.get("country") or incoming.get("country"),
    )


def merge_author_record(
    canonical_id: str, target: dict[str, Any], incoming: dict[str, Any]
) -> dict[str, Any]:
    """Deterministically merge an incoming author record into target."""
    aliases = sorted(set(target.get("aliases") or []) | set(incoming.get("aliases") or []))
    if target.get("display_name"):
        aliases = sorted(set(aliases) | {target["display_name"]})
    if incoming.get("display_name"):
        aliases = sorted(set(aliases) | {incoming["display_name"]})

    display_name = target.get("display_name") or incoming.get("display_name") or "Unknown"
    inc_name = incoming.get("display_name") or ""
    if display_name == "Unknown" and inc_name:
        display_name = inc_name

    orcid = target.get("orcid") or incoming.get("orcid")
    openalex_id = target.get("openalex_id") or incoming.get("openalex_id")

    t_conf = target.get("confidence") or "pubmed_unverified"
    i_conf = incoming.get("confidence") or "pubmed_unverified"
    confidence = t_conf if CONFIDENCE_RANK.get(t_conf, 0) >= CONFIDENCE_RANK.get(i_conf, 0) else i_conf

    aff_ids: list[str] = []
    for iid in list(target.get("affiliation_ids") or []) + list(incoming.get("affiliation_ids") or []):
        if iid and iid not in aff_ids:
            aff_ids.append(iid)

    return compact_author_record(
        canonical_id,
        {
            "display_name": display_name,
            "orcid": orcid,
            "openalex_id": openalex_id,
            "aliases": aliases,
            "affiliation_ids": aff_ids,
            "confidence": confidence,
            "opt_out": bool(target.get("opt_out") or incoming.get("opt_out")),
        },
    )


def resolve_merge_target(author_id: str, merge_map: dict[str, str]) -> str:
    """Resolve transitive merge chains with cycle protection."""
    seen: set[str] = set()
    curr = author_id
    while curr in merge_map and curr not in seen:
        seen.add(curr)
        curr = merge_map[curr]
    return curr


def apply_overrides(
    paper_authors: dict[str, dict[str, Any]],
    authors: dict[str, dict[str, Any]],
    overrides: dict[str, Any],
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """Apply merge, rename, and opt_out overrides deterministically."""
    merge_map: dict[str, str] = overrides.get("merge") or {}
    rename_map: dict[str, str] = overrides.get("rename") or {}
    opt_out_set: set[str] = {
        resolve_merge_target(aid, merge_map) for aid in (overrides.get("opt_out") or [])
    }

    # 1. Rewrite author_ids in paper_authors according to merge_map
    updated_papers: dict[str, dict[str, Any]] = {}
    for pmid_key, paper in paper_authors.items():
        new_authors = []
        for entry in paper.get("authors") or []:
            new_entry = dict(entry)
            new_entry["author_id"] = resolve_merge_target(entry["author_id"], merge_map)
            new_authors.append(new_entry)
        new_paper = dict(paper)
        new_paper["authors"] = new_authors
        updated_papers[pmid_key] = compact_paper_record(pmid_key, new_paper)

    # 2. Merge author records in authors dict
    updated_authors: dict[str, dict[str, Any]] = {}
    for aid in sorted(authors.keys()):
        record = dict(authors[aid])
        # Reset opt_out before re-applying current overrides so removing an opt_out works cleanly
        record.pop("opt_out", None)
        canonical_id = resolve_merge_target(aid, merge_map)
        if canonical_id not in updated_authors:
            updated_authors[canonical_id] = compact_author_record(canonical_id, record)
        else:
            updated_authors[canonical_id] = merge_author_record(
                canonical_id, updated_authors[canonical_id], record
            )

    # 3. Apply rename overrides
    for raw_aid, preferred_name in sorted(rename_map.items()):
        canonical_id = resolve_merge_target(raw_aid, merge_map)
        if canonical_id in updated_authors and preferred_name:
            rec = updated_authors[canonical_id]
            old_name = rec.get("display_name")
            aliases = set(rec.get("aliases") or [])
            if old_name:
                aliases.add(old_name)
            aliases.add(preferred_name)
            rec["display_name"] = preferred_name
            rec["aliases"] = sorted(aliases)

    # 4. Apply opt_out flags
    for aid in sorted(opt_out_set):
        if aid in updated_authors:
            updated_authors[aid]["opt_out"] = True

    return updated_papers, updated_authors


def rebuild_affiliations_from_papers(
    paper_authors: dict[str, dict[str, Any]],
    authors: dict[str, dict[str, Any]],
    institutions: dict[str, dict[str, Any]],
    max_items: int = 10,
) -> None:
    """Recompute each author's top affiliation_ids ranked by frequency across all synced papers."""
    inst_counts: dict[str, Counter[str]] = defaultdict(Counter)
    for paper in paper_authors.values():
        for entry in paper.get("authors") or []:
            aid = entry["author_id"]
            for iid in entry.get("institution_ids") or []:
                if iid:
                    inst_counts[aid][iid] += 1

    for aid, rec in authors.items():
        counts = inst_counts.get(aid)
        if counts:
            ordered = sorted(
                counts.items(),
                key=lambda kv: (
                    -kv[1],
                    ((institutions.get(kv[0]) or {}).get("name") or "").lower(),
                    kv[0],
                ),
            )
            rec["affiliation_ids"] = [iid for iid, _ in ordered[:max_items]]
        else:
            rec.pop("affiliation_ids", None)


def normalize_name_key(display_name: str) -> tuple[str, str] | None:
    """Return (normalized_last_name, first_initial) for duplicate auditing."""
    if not display_name:
        return None
    normalized = unicodedata.normalize("NFKD", display_name)
    ascii_name = normalized.encode("ascii", "ignore").decode("ascii").lower()
    tokens = [tok for tok in re.split(r"[^a-z]+", ascii_name) if tok]
    while len(tokens) > 2 and tokens[-1] in NAME_SUFFIXES:
        tokens.pop()
    if len(tokens) < 2:
        return None
    first_initial = tokens[0][0]
    last_name = tokens[-1]
    return (last_name, first_initial)


def compute_author_metrics(
    paper_authors: dict[str, dict[str, Any]],
    authors: dict[str, dict[str, Any]],
    institutions: dict[str, dict[str, Any]],
    claim_to_pmid: dict[str, str],
    pmid_to_claims: dict[str, list[str]],
    assertion_to_claims: dict[str, list[str]],
) -> dict[str, Any]:
    """Join paper_authors, authors, institutions, claims, and assertions into summary metrics."""
    pmid_to_assertions: dict[str, set[str]] = defaultdict(set)
    for assertion_id, claim_ids in assertion_to_claims.items():
        for cid in claim_ids:
            pmid = claim_to_pmid.get(cid)
            if pmid:
                pmid_to_assertions[pmid].add(assertion_id)

    all_pmids = set(pmid_to_claims.keys())
    matched_pmids = all_pmids & set(paper_authors.keys())
    missing_pmids = sorted(all_pmids - matched_pmids, key=lambda p: int(p.split(":")[1]))

    author_papers: dict[str, set[str]] = defaultdict(set)
    author_first: dict[str, set[str]] = defaultdict(set)
    author_last: dict[str, set[str]] = defaultdict(set)
    author_claims: dict[str, set[str]] = defaultdict(set)
    author_assertions: dict[str, set[str]] = defaultdict(set)

    total_authorships = 0
    orcid_authorships = 0

    for pmid_key in matched_pmids:
        paper = paper_authors[pmid_key]
        claims_for_paper = pmid_to_claims.get(pmid_key) or []
        assertions_for_paper = pmid_to_assertions.get(pmid_key) or set()

        for entry in paper.get("authors") or []:
            aid = entry["author_id"]
            total_authorships += 1
            rec = authors.get(aid) or {}
            if rec.get("orcid"):
                orcid_authorships += 1

            author_papers[aid].add(pmid_key)
            if entry.get("position") == "first":
                author_first[aid].add(pmid_key)
            if entry.get("position") == "last":
                author_last[aid].add(pmid_key)
            author_claims[aid].update(claims_for_paper)
            author_assertions[aid].update(assertions_for_paper)

    unique_authors_in_corpus = set(author_papers.keys())
    orcid_unique_authors = sum(
        1 for aid in unique_authors_in_corpus if (authors.get(aid) or {}).get("orcid")
    )

    ranked_rows: list[dict[str, Any]] = []
    opted_out_count = 0
    for aid in unique_authors_in_corpus:
        rec = authors.get(aid) or {}
        if rec.get("opt_out"):
            opted_out_count += 1
            continue
        aff_ids = rec.get("affiliation_ids") or []
        primary_inst = None
        if aff_ids:
            inst_obj = institutions.get(aff_ids[0]) or {}
            primary_inst = inst_obj.get("name") or aff_ids[0]
        ranked_rows.append(
            {
                "author_id": aid,
                "display_name": rec.get("display_name") or aid,
                "papers": len(author_papers[aid]),
                "first_author_papers": len(author_first[aid]),
                "last_author_papers": len(author_last[aid]),
                "claims": len(author_claims[aid]),
                "assertions_informed": len(author_assertions[aid]),
                "primary_institution": primary_inst or "—",
            }
        )

    ranked_rows.sort(
        key=lambda r: (
            -r["papers"],
            -r["claims"],
            -r["last_author_papers"],
            r["author_id"],
        )
    )

    top_100 = ranked_rows[:100]
    by_name_key: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in top_100:
        key = normalize_name_key(row["display_name"])
        if key:
            by_name_key[key].append(row)

    potential_duplicates: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for key in sorted(by_name_key.keys()):
        group = by_name_key[key]
        if len(group) > 1:
            for i in range(len(group)):
                for j in range(i + 1, len(group)):
                    potential_duplicates.append((group[i], group[j]))

    total_pmids = len(all_pmids)
    matched_count = len(matched_pmids)
    unique_author_count = len(unique_authors_in_corpus)

    return {
        "total_pmids": total_pmids,
        "matched_pmids": matched_count,
        "match_pct": (100.0 * matched_count / total_pmids) if total_pmids else 0.0,
        "missing_pmids": missing_pmids,
        "unique_authors": unique_author_count,
        "unique_institutions": len(institutions),
        "orcid_unique_authors": orcid_unique_authors,
        "orcid_unique_pct": (100.0 * orcid_unique_authors / unique_author_count)
        if unique_author_count
        else 0.0,
        "total_authorships": total_authorships,
        "orcid_authorships": orcid_authorships,
        "orcid_authorships_pct": (100.0 * orcid_authorships / total_authorships)
        if total_authorships
        else 0.0,
        "opted_out_count": opted_out_count,
        "top_25": ranked_rows[:25],
        "potential_duplicates": potential_duplicates,
    }


def format_bytes(size: int) -> str:
    """Format byte size in human-readable units."""
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / (1024 * 1024):.2f} MB"


def format_report(
    metrics: dict[str, Any],
    paper_authors_path: Path | None = None,
    authors_path: Path | None = None,
    institutions_path: Path | None = None,
) -> str:
    """Format human-readable pilot coverage & top-25 disease author audit report."""
    lines: list[str] = []
    lines.append("=== OpenAlex disease Author-Credit Pilot Report ===")
    lines.append(
        f"Accepted-claim PMIDs:   {metrics['total_pmids']} total | "
        f"{metrics['matched_pmids']} matched ({metrics['match_pct']:.2f}%) | "
        f"{len(metrics['missing_pmids'])} missing"
    )
    lines.append(
        f"Disambiguated authors:  {metrics['unique_authors']} unique | "
        f"ORCID coverage: {metrics['orcid_unique_authors']}/{metrics['unique_authors']} "
        f"({metrics['orcid_unique_pct']:.2f}% of unique authors), "
        f"{metrics['orcid_authorships']}/{metrics['total_authorships']} "
        f"({metrics['orcid_authorships_pct']:.2f}% of authorships)"
    )
    lines.append(f"Unique institutions:    {metrics['unique_institutions']}")
    if metrics["opted_out_count"]:
        lines.append(f"Opted-out authors:      {metrics['opted_out_count']} (excluded from tables)")

    for label, path in (
        ("paper_authors.jsonl", paper_authors_path),
        ("authors.jsonl", authors_path),
        ("institutions.jsonl", institutions_path),
    ):
        if path and path.exists():
            lines.append(f"{label + ':':24s}{format_bytes(path.stat().st_size)} ({path})")

    if metrics["missing_pmids"]:
        sample = ", ".join(metrics["missing_pmids"][:10])
        suffix = (
            f" ... (+{len(metrics['missing_pmids']) - 10} more)"
            if len(metrics["missing_pmids"]) > 10
            else ""
        )
        lines.append(f"Sample missing PMIDs:   {sample}{suffix}")

    lines.append("")
    lines.append("--- Top 25 disease Authors (by accepted-claim papers) ---")
    lines.append(
        "| Rank | Display Name | Author ID | Papers | First | Last | Claims | Assertions | Primary Institution |"
    )
    lines.append("|---:|---|---|---:|---:|---:|---:|---:|---|")
    for rank, row in enumerate(metrics["top_25"], start=1):
        lines.append(
            f"| {rank} | {row['display_name']} | {row['author_id']} | "
            f"{row['papers']} | {row['first_author_papers']} | {row['last_author_papers']} | "
            f"{row['claims']} | {row['assertions_informed']} | {row['primary_institution']} |"
        )

    lines.append("")
    dupes = metrics["potential_duplicates"]
    lines.append(f"--- Potential Duplicate Check (Top 100 Authors): {len(dupes)} pair(s) ---")
    if not dupes:
        lines.append("No same-(last_name, first_initial) pairs found among the top 100 authors.")
    else:
        for a, b in dupes:
            lines.append(
                f"  - {a['display_name']} ({a['author_id']}, {a['papers']} papers, {a['primary_institution']}) "
                f"<-> {b['display_name']} ({b['author_id']}, {b['papers']} papers, {b['primary_institution']})"
            )

    return "\n".join(lines)


def sync_paper_authors(
    claims_dir: Path = DEFAULT_CLAIMS_DIR,
    assertions_dir: Path = DEFAULT_ASSERTIONS_DIR,
    paper_authors_path: Path = DEFAULT_PAPER_AUTHORS,
    authors_path: Path = DEFAULT_AUTHORS,
    institutions_path: Path = DEFAULT_INSTITUTIONS,
    overrides_path: Path = DEFAULT_OVERRIDES,
    refresh: bool = False,
    limit: int | None = None,
    report_only: bool = False,
    batch_delay: float = BATCH_DELAY_SECONDS,
) -> dict[str, Any]:
    """Run the incremental OpenAlex author sync and return computed metrics."""
    pmid_digits_list, claim_to_pmid, pmid_to_claims = scan_accepted_claims(claims_dir)
    assertion_to_claims = scan_accepted_assertions(assertions_dir)
    overrides = load_overrides(overrides_path)

    paper_authors: dict[str, dict[str, Any]] = {}
    authors: dict[str, dict[str, Any]] = {}
    institutions: dict[str, dict[str, Any]] = {}

    if not refresh:
        paper_authors = read_jsonl_map(paper_authors_path, "pmid")
        authors = read_jsonl_map(authors_path, "author_id")
        institutions = read_jsonl_map(institutions_path, "id")

    if not report_only:
        if refresh:
            to_fetch = list(pmid_digits_list)
        else:
            to_fetch = [d for d in pmid_digits_list if f"PMID:{d}" not in paper_authors]

        if limit is not None:
            to_fetch = to_fetch[: max(0, limit)]

        total_batches = (len(to_fetch) + BATCH_SIZE - 1) // BATCH_SIZE
        if to_fetch:
            print(
                f"Fetching {len(to_fetch)} PMIDs from OpenAlex in {total_batches} batch(es)...",
                file=sys.stderr,
            )

        for batch_idx in range(total_batches):
            batch = to_fetch[batch_idx * BATCH_SIZE : (batch_idx + 1) * BATCH_SIZE]
            works = fetch_openalex_batch(batch)
            for work in works:
                pmid_key, paper_entry, author_records, inst_records = parse_openalex_work(work)
                if not pmid_key or not paper_entry:
                    continue
                paper_authors[pmid_key] = paper_entry
                for iid, irec in inst_records.items():
                    if iid not in institutions:
                        institutions[iid] = irec
                    else:
                        institutions[iid] = merge_institution_record(institutions[iid], irec)
                for aid, arec in author_records.items():
                    if aid not in authors:
                        authors[aid] = arec
                    else:
                        authors[aid] = merge_author_record(aid, authors[aid], arec)

            if (batch_idx + 1) % 10 == 0 or (batch_idx + 1) == total_batches:
                print(
                    f"  batch {batch_idx + 1}/{total_batches} done "
                    f"({len(paper_authors)} papers, {len(authors)} authors, "
                    f"{len(institutions)} institutions)",
                    file=sys.stderr,
                )
            if batch_idx + 1 < total_batches and batch_delay > 0:
                time.sleep(batch_delay)

        paper_authors, authors = apply_overrides(paper_authors, authors, overrides)
        rebuild_affiliations_from_papers(paper_authors, authors, institutions)

        write_sorted_jsonl(institutions_path, institutions)
        write_sorted_jsonl(authors_path, authors)
        write_sorted_jsonl(paper_authors_path, paper_authors)

    return compute_author_metrics(
        paper_authors=paper_authors,
        authors=authors,
        institutions=institutions,
        claim_to_pmid=claim_to_pmid,
        pmid_to_claims=pmid_to_claims,
        assertion_to_claims=assertion_to_claims,
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Sync OpenAlex paper authorship metadata for accepted disease claims."
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Re-fetch all PMIDs from OpenAlex instead of running incrementally.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Maximum number of unsynced PMIDs to fetch in this run (for smoke testing).",
    )
    parser.add_argument(
        "--report",
        action="store_true",
        help="Print the coverage & top-25 disease author audit report after syncing.",
    )
    parser.add_argument(
        "--report-only",
        action="store_true",
        help="Skip OpenAlex API calls and print the report from existing local JSONL files.",
    )
    parser.add_argument(
        "--claims-dir",
        type=Path,
        default=DEFAULT_CLAIMS_DIR,
        help="Directory containing accepted claim JSON files.",
    )
    parser.add_argument(
        "--assertions-dir",
        type=Path,
        default=DEFAULT_ASSERTIONS_DIR,
        help="Directory containing accepted assertion JSON files.",
    )
    parser.add_argument(
        "--paper-authors",
        type=Path,
        default=DEFAULT_PAPER_AUTHORS,
        help="Output path for paper_authors.jsonl.",
    )
    parser.add_argument(
        "--authors",
        type=Path,
        default=DEFAULT_AUTHORS,
        help="Output path for authors.jsonl.",
    )
    parser.add_argument(
        "--institutions",
        type=Path,
        default=DEFAULT_INSTITUTIONS,
        help="Output path for institutions.jsonl.",
    )
    parser.add_argument(
        "--overrides",
        type=Path,
        default=DEFAULT_OVERRIDES,
        help="Path to author_overrides.yaml.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    metrics = sync_paper_authors(
        claims_dir=args.claims_dir,
        assertions_dir=args.assertions_dir,
        paper_authors_path=args.paper_authors,
        authors_path=args.authors,
        institutions_path=args.institutions,
        overrides_path=args.overrides,
        refresh=args.refresh,
        limit=args.limit,
        report_only=args.report_only,
    )
    print(format_report(metrics, args.paper_authors, args.authors, args.institutions))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
