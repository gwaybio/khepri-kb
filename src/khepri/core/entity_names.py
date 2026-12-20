"""Backfill human-readable entity names in ``knowledge-graph/seeds/entity_names.csv``.

Claims reference entities by CURIE (``NCBIGene:7157``, ``HP:0001250``, ``CVCL_0030``).
The graph builders take display names from seed Cypher nodes, else from
``entity_names.csv``; anything else enters the graph as a bare id ("id only").

This module finds every entity in the deterministic graph plan (accepted claims'
``related_nodes`` plus seed nodes) that has no name in either place, and resolves it
through public biomedical APIs:

1. SRI Node Normalizer (one batched POST; genes, diseases, phenotypes, chemicals, ...)
2. Cellosaurus (bare ``CVCL_*`` cell-line accessions)
3. UniProt (``UniProtKB:*`` proteins)
4. EBI OLS4 (other ontology CURIEs: HP, MP, GO, MONDO, CHEBI, EFO, NCIT, ...)

Existing rows are never overwritten, seed files and claims are never touched, and
transient API failures only log a warning. Dry run by default; ``apply=True`` writes
the merged CSV sorted by id with LF line endings.
"""
from __future__ import annotations

import argparse
import csv
import re
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import requests

from khepri.core.graph_builder import BuildError, load_inputs, make_plan, split_statements

CSV_REL = Path("knowledge-graph") / "seeds" / "entity_names.csv"

SRI_NODE_NORM_URL = "https://nodenormalization-sri.renci.org/1.5/get_normalized_nodes"
OLS4_TERMS_URL = "https://www.ebi.ac.uk/ols4/api/terms"
CELLOSAURUS_URL = "https://api.cellosaurus.org/cell-line/{acc}"
UNIPROT_URL = "https://rest.uniprot.org/uniprotkb/{acc}.json"

DEFAULT_BATCH_SIZE = 250
DEFAULT_WORKERS = 8

_SEED_NODE_RE = re.compile(r"MERGE\s+\((\w+):(\w+)\s*\{\s*id\s*:\s*'([^']+)'\s*\}\)")
_SEED_NAME_RE = re.compile(r"\b\w+\.(?:name|symbol)\s*=\s*'([^']+)'")
_SEED_MAP_NAME_RE = re.compile(r"\+=\s*\{[^}]*\b(?:name|symbol)\s*:\s*'([^']+)'")


def _clean_name(raw: Any) -> str | None:
    if raw is None:
        return None
    s = " ".join(str(raw).split()).strip()
    return s or None


def seed_names(seed_files: list[Path], entity_labels: set[str]) -> dict[str, str]:
    """Map seed entity id -> name/symbol set in the same MERGE statement."""
    names: dict[str, str] = {}
    for sf in seed_files:
        for st in split_statements(sf):
            m = _SEED_NODE_RE.search(st)
            if not m or m.group(2) not in entity_labels:
                continue
            nm = _SEED_NAME_RE.search(st) or _SEED_MAP_NAME_RE.search(st)
            if nm:
                names[m.group(3)] = nm.group(1)
    return names


def load_existing_csv(csv_path: Path) -> tuple[list[str], dict[str, dict[str, str]]]:
    """Read entity_names.csv -> (fieldnames, {id: row}). Rows without a name are dropped."""
    fields = ["id", "name"]
    rows: dict[str, dict[str, str]] = {}
    if not csv_path.is_file():
        return fields, rows
    with csv_path.open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames and "id" in reader.fieldnames and "name" in reader.fieldnames:
            fields = list(reader.fieldnames)
        for row in reader:
            ident = (row.get("id") or "").strip()
            name = _clean_name(row.get("name"))
            if ident and name:
                rows[ident] = {k: (row.get(k) or "") for k in fields} | {"id": ident, "name": name}
    return fields, rows


def write_entity_names_csv(csv_path: Path, fields: list[str], rows: dict[str, dict[str, str]]) -> None:
    """Write rows sorted by id (then label, if present) with LF line endings."""
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, lineterminator="\n", extrasaction="ignore")
        w.writeheader()
        for _ident, row in sorted(rows.items(), key=lambda kv: (kv[0], kv[1].get("label", ""))):
            w.writerow({k: row.get(k, "") for k in fields})


def find_missing_entities(
    repo_root: Path, csv_path: Path | None = None
) -> tuple[list[str], dict[str, dict[str, str]], list[tuple[str, str]], int]:
    """Return (csv fieldnames, existing rows, missing (id, label) pairs, total plan entities)."""
    root = Path(repo_root)
    plan = make_plan(load_inputs(root, validate=False))
    named_in_seed = seed_names(plan["seed_files"], plan["entity_labels"])
    fields, existing = load_existing_csv(csv_path or root / CSV_REL)
    missing = [
        (ident, label)
        for ident, label in sorted(plan["entities"].items())
        if ident not in existing and ident not in named_in_seed
    ]
    return fields, existing, missing, len(plan["entities"])


def resolve_via_sri(
    curies: list[str],
    *,
    batch_size: int = DEFAULT_BATCH_SIZE,
    timeout: float = 15.0,
    session: Any = None,
) -> dict[str, str]:
    """Batch-resolve CURIEs via SRI Node Normalizer -> {curie: canonical label}."""
    if not curies:
        return {}
    sess = session or requests.Session()
    resolved: dict[str, str] = {}
    for start in range(0, len(curies), batch_size):
        batch = curies[start : start + batch_size]
        try:
            resp = sess.post(
                SRI_NODE_NORM_URL,
                json={"curies": batch, "conflate": False, "drug_chemical_conflate": True},
                timeout=timeout,
            )
            resp.raise_for_status()
            payload = resp.json()
        except Exception as exc:  # noqa: BLE001 - never crash on a transient API failure
            print(
                f"WARNING: SRI Node Normalizer batch {start}-{start + len(batch)} failed: {exc}",
                file=sys.stderr,
            )
            continue
        if not isinstance(payload, dict):
            continue
        for curie in batch:
            entry = payload.get(curie)
            if not isinstance(entry, dict):
                continue
            label = _clean_name((entry.get("id") or {}).get("label"))
            if not label:
                for eq in entry.get("equivalent_identifiers") or []:
                    if isinstance(eq, dict) and (label := _clean_name(eq.get("label"))):
                        break
            if label:
                resolved[curie] = label
    return resolved


def resolve_via_cellosaurus(curie: str, *, timeout: float = 6.0, session: Any = None) -> str | None:
    """Resolve a bare Cellosaurus accession (CVCL_*) to its cell-line name."""
    if not curie.startswith("CVCL_"):
        return None
    sess = session or requests.Session()
    try:
        resp = sess.get(CELLOSAURUS_URL.format(acc=curie), params={"format": "json"}, timeout=timeout)
        if resp.status_code != 200:
            return None
        cl_list = ((resp.json().get("Cellosaurus") or {}).get("cell-line-list")) or []
        if not cl_list:
            return None
        name_list = [e for e in cl_list[0].get("name-list") or [] if isinstance(e, dict)]
        for entry in name_list:
            if entry.get("type") == "identifier" and (nm := _clean_name(entry.get("value"))):
                return nm
        for entry in name_list:
            if nm := _clean_name(entry.get("value")):
                return nm
    except Exception:  # noqa: BLE001
        return None
    return None


def resolve_via_uniprot(curie: str, *, timeout: float = 6.0, session: Any = None) -> str | None:
    """Resolve UniProtKB:* to its recommended protein name (or submission / gene name)."""
    if not curie.startswith("UniProtKB:"):
        return None
    acc = curie.split(":", 1)[1].strip()
    if not acc:
        return None
    sess = session or requests.Session()
    try:
        resp = sess.get(UNIPROT_URL.format(acc=acc), timeout=timeout)
        if resp.status_code != 200:
            return None
        data = resp.json()
        pdesc = data.get("proteinDescription") or {}
        if nm := _clean_name(((pdesc.get("recommendedName") or {}).get("fullName") or {}).get("value")):
            return nm
        for sub in pdesc.get("submissionNames") or []:
            if nm := _clean_name(((sub or {}).get("fullName") or {}).get("value")):
                return nm
        for gene in data.get("genes") or []:
            if nm := _clean_name(((gene or {}).get("geneName") or {}).get("value")):
                return nm
    except Exception:  # noqa: BLE001
        return None
    return None


def resolve_via_ols4(curie: str, *, timeout: float = 6.0, session: Any = None) -> str | None:
    """Resolve an ontology CURIE (HP, MP, GO, MONDO, CHEBI, EFO, NCIT, ...) via EBI OLS4."""
    if ":" not in curie:
        return None
    sess = session or requests.Session()
    try:
        resp = sess.get(OLS4_TERMS_URL, params={"obo_id": curie, "size": 1}, timeout=timeout)
        if resp.status_code != 200:
            return None
        terms = ((resp.json().get("_embedded") or {}).get("terms")) or []
        return _clean_name(terms[0].get("label")) if terms else None
    except Exception:  # noqa: BLE001
        return None


def _resolve_single_fallback(ident: str, label: str) -> tuple[str, str, str | None, str]:
    """Dispatch one CURIE that SRI did not resolve to its most appropriate fallback API."""
    if ident.startswith("CVCL_"):
        return ident, label, resolve_via_cellosaurus(ident), "cellosaurus"
    if ident.startswith("UniProtKB:"):
        return ident, label, resolve_via_uniprot(ident), "uniprot"
    if ":" in ident and not ident.startswith(("NC_", "CLINICALTRIALS:", "UMLS:", "PUBCHEM.COMPOUND:")):
        return ident, label, resolve_via_ols4(ident), "ols4"
    return ident, label, None, "none"


def resolve_missing_names(
    missing: list[tuple[str, str]],
    *,
    batch_size: int = DEFAULT_BATCH_SIZE,
    workers: int = DEFAULT_WORKERS,
) -> tuple[dict[tuple[str, str], tuple[str, str]], dict[str, int]]:
    """Resolve (id, label) pairs -> {(id, label): (name, source)}, plus per-source counts."""
    resolved: dict[tuple[str, str], tuple[str, str]] = {}
    counts = {"sri": 0, "cellosaurus": 0, "uniprot": 0, "ols4": 0}
    if not missing:
        return resolved, counts

    # SRI does not index bare CVCL_ accessions or RefSeq NC_ ids.
    sri_map = resolve_via_sri(
        [i for i, _ in missing if ":" in i and not i.startswith("NC_")], batch_size=batch_size
    )
    rest: list[tuple[str, str]] = []
    for ident, label in missing:
        if ident in sri_map:
            resolved[(ident, label)] = (sri_map[ident], "sri")
            counts["sri"] += 1
        else:
            rest.append((ident, label))

    if rest:
        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            futs = [pool.submit(_resolve_single_fallback, i, lbl) for i, lbl in rest]
            for fut in as_completed(futs):
                ident, label, nm, src = fut.result()
                if nm:
                    resolved[(ident, label)] = (nm, src)
                    if src in counts:
                        counts[src] += 1
    return resolved, counts


def refresh_entity_names(
    repo_root: Path,
    *,
    csv_path: Path | None = None,
    apply: bool = False,
    batch_size: int = DEFAULT_BATCH_SIZE,
    workers: int = DEFAULT_WORKERS,
) -> dict[str, Any]:
    """Resolve every unnamed graph entity; write the merged CSV only when ``apply`` is set."""
    target = csv_path or Path(repo_root) / CSV_REL
    fields, existing, missing, total = find_missing_entities(repo_root, target)
    resolved, counts = resolve_missing_names(missing, batch_size=batch_size, workers=workers)

    merged = dict(existing)
    added: list[dict[str, str]] = []
    for (ident, label), (name, src) in sorted(resolved.items()):
        merged[ident] = {"id": ident, "label": label, "name": name}
        added.append({"id": ident, "label": label, "name": name, "source": src})
    if apply and resolved:
        write_entity_names_csv(target, fields, merged)

    return {
        "csv_path": target,
        "total_entities": total,
        "before_count": len(existing),
        "missing_before": len(missing),
        "newly_resolved": len(resolved),
        "after_count": len(merged),
        "still_unnamed": len(missing) - len(resolved),
        "unresolved": sorted(set(missing) - set(resolved)),
        "added": added,
        "by_source": counts,
        "applied": bool(apply),
    }


def run_refresh_entity_names(
    repo_root: Path,
    *,
    apply: bool = False,
    csv_path: Path | None = None,
    batch_size: int = DEFAULT_BATCH_SIZE,
    workers: int = DEFAULT_WORKERS,
) -> int:
    """CLI entry: print the report (and the rows a dry run would add). Returns an exit code."""
    try:
        rep = refresh_entity_names(
            repo_root, csv_path=csv_path, apply=apply, batch_size=batch_size, workers=workers
        )
    except BuildError as exc:
        print(f"ERROR: cannot compute the graph plan:\n{exc}", file=sys.stderr)
        return 1
    verb = "added" if apply else "would add"
    for row in rep["added"]:
        print(f"{verb}: {row['id']},{row['name']}  [{row['label']}, {row['source']}]")
    for ident, label in rep["unresolved"]:
        print(f"unresolved: {ident} [{label}]")
    mode = "" if apply else " [DRY RUN, pass --apply to write]"
    print(
        f"entity_names.csv{mode}: {rep['before_count']} -> {rep['after_count']} named "
        f"(+{rep['newly_resolved']} resolved from {rep['missing_before']} missing; "
        f"{rep['still_unnamed']} still id-only) | sources={rep['by_source']}"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    from khepri.config import find_repo_root

    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--repo-root", type=Path, default=None)
    ap.add_argument("--apply", action="store_true", help="write entity_names.csv (default: dry run)")
    ap.add_argument("--csv", type=Path, default=None, help=f"path to entity_names.csv (default: {CSV_REL})")
    ap.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE, help="SRI batch size")
    ap.add_argument("--workers", type=int, default=DEFAULT_WORKERS, help="fallback HTTP worker threads")
    a = ap.parse_args(argv)
    root = a.repo_root.resolve() if a.repo_root else find_repo_root()
    return run_refresh_entity_names(
        root, apply=a.apply, csv_path=a.csv, batch_size=a.batch_size, workers=a.workers
    )


if __name__ == "__main__":
    sys.exit(main())
