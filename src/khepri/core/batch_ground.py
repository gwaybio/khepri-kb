#!/usr/bin/env python3
"""Batch ontology & RTX-KG2 grounding helper for the grounder (FETA Stage 2).

Collapses Grounder's 7-9 sequential API lookup turns (SRI Name Resolver, Node Normalizer,
EBI OLS4, RTX-KG2 check_edge_exists) into ONE parallelized CLI call, backed by a
canonical disease core CURIE cache for the ~45 most frequent disease entities.

Usage:
  uv run python scripts/batch_ground_lookup.py \
      --names "disease,compound,plexiform compound,MEK1" \
      --curies "MONDO:0018975,CHEBI:90227" \
      --triples "CHEBI:90227|MONDO:0018975,UniProtKB:P21359|NCBIGene:3845" \
      --taxon NCBITaxon:9606
"""
from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import requests

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

SRI_NAME_URL = "https://name-resolution-sri.renci.org/lookup"
SRI_NORM_URL = "https://nodenormalization-sri.renci.org/get_normalized_nodes"
OLS4_SEARCH_URL = "https://www.ebi.ac.uk/ols4/api/search"

# Verified canonical CURIEs for the highest-frequency disease entities (zero network latency).
disease_CORE_CACHE: dict[str, dict[str, str]] = {}


def lookup_name(name: str, taxon: str | None = "NCBITaxon:9606", timeout: int = 20) -> dict[str, Any]:
    """Resolve an entity name using disease core cache, then SRI Name Resolver + OLS4."""
    key = " ".join(name.strip().lower().split())
    if key in disease_CORE_CACHE:
        hit = dict(disease_CORE_CACHE[key])
        hit["source"] = "disease_core_cache"
        return {"query": name, "cache_hit": True, "best": hit, "candidates": [hit]}

    candidates: list[dict[str, Any]] = []
    errors: list[str] = []

    # 1. SRI Name Resolver
    params: dict[str, Any] = {"string": name, "offset": 0, "limit": 5}
    if taxon:
        params["only_taxa"] = taxon
    try:
        resp = requests.post(SRI_NAME_URL, params=params, timeout=timeout)
        if resp.ok:
            for item in (resp.json() or [])[:5]:
                candidates.append({
                    "id": item.get("curie", ""),
                    "label": item.get("label", ""),
                    "types": (item.get("types") or [])[:3],
                    "taxa": item.get("taxa") or [],
                    "source": "sri_name_resolver",
                })
        else:
            errors.append(f"sri_name_resolver HTTP {resp.status_code}")
    except Exception as exc:
        errors.append(f"sri_name_resolver: {exc}")

    # 2. OLS4 fallback/supplement (great for HPO/MONDO/CL/UBERON/GO/ECO/EFO)
    if not candidates:
        try:
            resp = requests.get(
                OLS4_SEARCH_URL,
                params={"q": name, "rows": 5, "exact": "false"},
                timeout=timeout,
            )
            if resp.ok:
                docs = ((resp.json() or {}).get("response") or {}).get("docs") or []
                for doc in docs[:5]:
                    obo_id = doc.get("obo_id") or ""
                    if ":" in obo_id:
                        candidates.append({
                            "id": obo_id,
                            "label": doc.get("label", ""),
                            "ontology": doc.get("ontology_name", ""),
                            "source": "ols4",
                        })
            else:
                errors.append(f"ols4 HTTP {resp.status_code}")
        except Exception as exc:
            errors.append(f"ols4: {exc}")

    return {
        "query": name,
        "cache_hit": False,
        "best": candidates[0] if candidates else None,
        "candidates": candidates,
        **({"errors": errors} if errors else {}),
    }


def normalize_curies(curies: list[str], timeout: int = 20) -> dict[str, Any]:
    """Batch-normalize CURIEs via SRI Node Normalizer in one HTTP request."""
    if not curies:
        return {}
    try:
        resp = requests.post(SRI_NORM_URL, json={"curies": curies}, timeout=timeout)
        resp.raise_for_status()
        raw = resp.json() or {}
        out: dict[str, Any] = {}
        for c in curies:
            entry = raw.get(c)
            if not entry:
                out[c] = None
            else:
                ident = entry.get("id") or {}
                out[c] = {
                    "canonical_id": ident.get("identifier", c),
                    "label": ident.get("label", ""),
                    "types": (entry.get("type") or [])[:4],
                }
        return out
    except Exception as exc:
        return {"error": str(exc)}


def check_triple(spec: str, timeout: int = 25) -> dict[str, Any]:
    """Check a 'SUBJECT|OBJECT' or 'SUBJECT|PREDICATE|OBJECT' triple in RTX-KG2."""
    parts = [p.strip() for p in spec.split("|") if p.strip()]
    if len(parts) == 2:
        subj, obj = parts
        preds = None
    elif len(parts) == 3:
        subj, pred, obj = parts
        preds = [pred if pred.startswith("biolink:") else f"biolink:{pred.lower()}"]
    else:
        return {"spec": spec, "error": "Expected 'SUBJECT|OBJECT' or 'SUBJECT|PREDICATE|OBJECT'"}

    try:
        from literature.rtx_kg2 import check_edge_exists

        hits = check_edge_exists(subj, obj, predicates=preds, timeout=timeout)
        return {
            "spec": spec,
            "n_matches": len(hits),
            "matches": [
                {
                    "predicate": h.predicate,
                    "n_sources": h.n_sources,
                    "pmids": h.pmids[:10],
                }
                for h in hits[:5]
            ],
        }
    except Exception as exc:
        return {"spec": spec, "error": str(exc)}


def run_batch(
    names: list[str],
    curies: list[str],
    triples: list[str],
    taxon: str | None = "NCBITaxon:9606",
    timeout: int = 20,
) -> dict[str, Any]:
    """Execute all name, CURIE, and RTX-KG2 triple lookups in parallel."""
    result: dict[str, Any] = {"names": {}, "normalized_curies": {}, "rtx_kg2_triples": []}

    with ThreadPoolExecutor(max_workers=8) as pool:
        name_futs = {n: pool.submit(lookup_name, n, taxon, timeout) for n in names}
        triple_futs = [pool.submit(check_triple, t, timeout) for t in triples]

        for n, fut in name_futs.items():
            result["names"][n] = fut.result()

        # Auto-normalize both explicitly passed CURIEs and top resolved CURIEs
        all_curies = list(dict.fromkeys([
            *curies,
            *(
                v["best"]["id"]
                for v in result["names"].values()
                if v.get("best") and v["best"].get("id") and not v.get("cache_hit")
            ),
        ]))
        if all_curies:
            result["normalized_curies"] = normalize_curies(all_curies, timeout=timeout)

        result["rtx_kg2_triples"] = [fut.result() for fut in triple_futs]

    return result


def _split_csv(val: str) -> list[str]:
    return [x.strip() for x in val.split(",") if x.strip()]


def main() -> None:
    parser = argparse.ArgumentParser(description="Batch ontology + RTX-KG2 grounding helper for the grounder.")
    parser.add_argument("--names", default="", help="Comma-separated entity names to resolve.")
    parser.add_argument("--curies", default="", help="Comma-separated CURIEs to normalize via SRI Node Normalizer.")
    parser.add_argument("--triples", default="", help="Comma-separated 'SUBJ|OBJ' or 'SUBJ|PRED|OBJ' specs for RTX-KG2.")
    parser.add_argument("--taxon", default="NCBITaxon:9606", help="Taxon filter for SRI Name Resolver (empty to disable).")
    parser.add_argument("--timeout", type=int, default=20, help="Per-request HTTP timeout in seconds.")
    args = parser.parse_args()

    out = run_batch(
        names=_split_csv(args.names),
        curies=_split_csv(args.curies),
        triples=_split_csv(args.triples),
        taxon=args.taxon or None,
        timeout=args.timeout,
    )
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
