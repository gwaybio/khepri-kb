"""Update README.md live KPI stats block and regenerate claims/provenance.csv."""
from __future__ import annotations

import csv
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def load_all_claims(repo_root: Path) -> list[dict[str, Any]]:
    """Load every claim JSON from claims/{accepted,pending,rejected}."""
    claims: list[dict[str, Any]] = []
    for folder in ("accepted", "pending", "rejected"):
        directory = repo_root / "claims" / folder
        if not directory.is_dir():
            continue
        for f in sorted(directory.glob("*.json")):
            try:
                claims.append(json.loads(f.read_text(encoding="utf-8")))
            except json.JSONDecodeError:
                continue
    return claims


def count_json(directory: Path) -> int:
    if not directory.is_dir():
        return 0
    return sum(1 for _ in directory.glob("*.json"))


def build_provenance(claims: list[dict[str, Any]]) -> list[tuple[str, str, str]]:
    """Return sorted rows for ACCEPTED claims only: (source_pmid, source_doi, claim_id)."""
    rows = [
        (
            c.get("source_pmid") or "",
            c.get("source_doi") or "",
            c.get("claim_id", ""),
        )
        for c in claims
        if c.get("status") == "accepted"
    ]
    return sorted(rows, key=lambda r: (r[0] or r[1], r[2]))


def unique_papers(claims: list[dict[str, Any]]) -> int:
    """Count distinct papers with at least one claim file, by PMID (preferred) or DOI."""
    seen = {c.get("source_pmid") or c.get("source_doi") for c in claims}
    seen.discard(None)
    seen.discard("")
    return len(seen)


def unique_triples(claims: list[dict[str, Any]]) -> int:
    """Count distinct (subject_id, predicate, object_id, polarity) triples across accepted claims."""
    seen: set[tuple[str, str, str, str]] = set()
    for c in claims:
        if c.get("status") != "accepted":
            continue
        t = c.get("semantic_triple")
        if not isinstance(t, dict):
            continue
        subj = t.get("subject_id")
        pred = t.get("predicate")
        obj = t.get("object_id")
        if subj and pred and obj:
            pol = t.get("result_polarity") or "positive"
            seen.add((subj, pred, obj, pol))
    return len(seen)


def write_provenance(rows: list[tuple[str, str, str]], provenance_csv: Path) -> None:
    provenance_csv.parent.mkdir(parents=True, exist_ok=True)
    with provenance_csv.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(["source_pmid", "source_doi", "claim_id"])
        writer.writerows(rows)


def build_stats_block(
    accepted: int, triples: int, pending: int, papers: int, updated: str
) -> str:
    return (
        "<!-- STATS_START -->\n"
        "| 🧬 Accepted claims | 🔗 Unique triples | ⏳ Pending claims | 📄 Papers processed | 🕐 Updated |\n"
        "|:-----------------:|:-----------------:|:-----------------:|:-------------------:|:----------:|\n"
        f"| {accepted} | {triples} | {pending} | {papers} | {updated} |\n"
        "<!-- STATS_END -->"
    )


def collect_stats(repo_root: Path) -> dict[str, Any]:
    """Compute live KPI counts for a Khepri-KB repository without modifying files."""
    claims = load_all_claims(repo_root)
    accepted = count_json(repo_root / "claims" / "accepted")
    triples = unique_triples(claims)
    pending = count_json(repo_root / "claims" / "pending")
    rejected = count_json(repo_root / "claims" / "rejected")
    papers = unique_papers(claims)
    updated = datetime.now(timezone.utc).strftime("%Y-%m-%d UTC")
    return {
        "accepted": accepted,
        "unique_triples": triples,
        "triples": triples,
        "pending": pending,
        "rejected": rejected,
        "papers": papers,
        "updated": updated,
    }


def update_repo_stats(repo_root: Path) -> dict[str, Any]:
    """Recompute stats, rewrite claims/provenance.csv, and update README.md."""
    readme = repo_root / "README.md"
    text = readme.read_text(encoding="utf-8")
    if "<!-- STATS_START -->" not in text or "<!-- STATS_END -->" not in text:
        raise ValueError(f"{readme} missing <!-- STATS_START --> / <!-- STATS_END --> anchors")

    claims = load_all_claims(repo_root)
    provenance = build_provenance(claims)
    prov_path = repo_root / "claims" / "provenance.csv"
    write_provenance(provenance, prov_path)

    stats = collect_stats(repo_root)
    new_block = build_stats_block(
        stats["accepted"], stats["unique_triples"], stats["pending"], stats["papers"], stats["updated"]
    )
    new_text = re.sub(
        r"<!-- STATS_START -->.*?<!-- STATS_END -->",
        new_block,
        text,
        flags=re.DOTALL,
    )
    readme.write_text(new_text, encoding="utf-8")
    return {
        **stats,
        "provenance_rows": len(provenance),
        "provenance_csv": str(prov_path),
    }


update_readme_stats = update_repo_stats
