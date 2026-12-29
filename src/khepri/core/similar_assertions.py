"""List pairs of Assertions that may say the same thing, so a reviewer can compare them. Read-only.

It nominates pairs and never merges. Two Assertions are the same only if their conclusion and scope
match, which needs reading: sharing claims is not enough, and the same conclusion can rest on
different claims in different words.
"""
from __future__ import annotations

import argparse
import json
import math
from collections import Counter
from collections.abc import Iterable
from itertools import combinations
from pathlib import Path
from typing import Any

from khepri.core.search import tokens


def normalize_record(raw: Any, *, fallback_id: str | None = None) -> dict[str, Any]:
    """Normalize either an Assertion v1.0.0 object or a legacy record into {id, statement, scope, claims}."""
    if not isinstance(raw, dict):
        raise TypeError(f"Expected Assertion JSON object, got {type(raw).__name__}")

    aid = raw.get("assertion_id") or raw.get("id") or fallback_id
    if not aid:
        raise KeyError("assertion_id")

    statement = raw["statement"]
    scope = raw["scope"]

    if "claims" in raw and raw["claims"] is not None:
        raw_claims = raw["claims"]
        if not isinstance(raw_claims, list):
            raise TypeError(f"{aid}: 'claims' must be a list")
        claims = [str(c) for c in raw_claims]
    elif "argument" in raw and raw["argument"] is not None:
        raw_arg = raw["argument"]
        if not isinstance(raw_arg, list):
            raise TypeError(f"{aid}: 'argument' must be a list")
        claims = []
        for entry in raw_arg:
            if not isinstance(entry, dict) or "claim_id" not in entry:
                raise TypeError(f"{aid}: each 'argument' entry must be an object with 'claim_id'")
            claims.append(str(entry["claim_id"]))
    else:
        raise KeyError("argument")

    return {"id": str(aid), "statement": str(statement), "scope": str(scope), "claims": claims}


def load_records(paths: Iterable[Path]) -> list[dict[str, Any]]:
    """Load Assertion records from JSON files (single object or list) and/or directories of *.json files."""
    files: list[Path] = []
    for p in paths:
        if p.is_dir():
            files.extend(sorted(f for f in p.rglob("*.json") if f.is_file() and f.name != "schema.json"))
        else:
            files.append(p)

    records: list[dict[str, Any]] = []
    for f in files:
        data = json.loads(f.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            records.append(normalize_record(data, fallback_id=f.stem))
        elif isinstance(data, list):
            for item in data:
                records.append(normalize_record(item))
        else:
            raise TypeError(f"{f}: expected JSON object or list of objects, got {type(data).__name__}")
    return records


def wording(a: dict[str, Any], b: dict[str, Any]) -> float:
    """Cosine similarity of the words in the statement and scope, 0 to 1."""
    x, y = (Counter(tokens(f"{r['statement']} {r['scope']}")) for r in (a, b))
    size = math.sqrt(sum(v * v for v in x.values()) * sum(v * v for v in y.values()))
    return sum(x[t] * y[t] for t in x) / size if size else 0.0


def similar(records: list[dict[str, Any]], min_wording: float = 0.35, min_shared: float = 0.5) -> list[dict[str, Any]]:
    """Pairs with alike wording, or where one shares at least min_shared of the smaller claim list."""
    norm = [normalize_record(r) for r in records]
    ids = [r["id"] for r in norm]
    if len(ids) != len(set(ids)):
        raise ValueError(f"repeated Assertion id: {sorted(i for i, n in Counter(ids).items() if n > 1)}")
    pairs = []
    for a, b in combinations(sorted(norm, key=lambda r: r["id"]), 2):
        shared = sorted(set(a["claims"]) & set(b["claims"]))
        overlap = len(shared) / max(1, min(len(set(a["claims"])), len(set(b["claims"]))))
        alike = wording(a, b)
        if alike >= min_wording or overlap >= min_shared:
            pairs.append(
                {
                    "ids": [a["id"], b["id"]],
                    "wording": round(alike, 2),
                    "shared_claims": shared,
                    "statements": [a["statement"], b["statement"]],
                    "scopes": [a["scope"], b["scope"]],
                }
            )
    return sorted(pairs, key=lambda p: (-p["wording"], -len(p["shared_claims"]), p["ids"]))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="khepri similar-assertions",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--min-wording", type=float, default=0.35)
    parser.add_argument("--min-shared", type=float, default=0.5)
    ns = parser.parse_args(argv)
    try:
        found = similar(load_records(ns.files), ns.min_wording, ns.min_shared)
    except (ValueError, KeyError, TypeError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(found, indent=1, ensure_ascii=False))
    return 0
