#!/usr/bin/env python3
"""Detect accepted Assertions that have new matching claims since their `corpus_commit`.

Supports `claim_update` re-evaluation triage: after new papers/claims land on `main`,
identifies which accepted Assertions in `assertions/accepted/` have newly accepted
claims matching their specific grounded CURIEs, ranked by new PMID and claim counts.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from khepri.config import find_repo_root, load_config
from khepri.core.questions import (
    GENERIC_DISEASE_CURIES,
    _extract_claim_curies,
    load_backlog,
    normalize_pmid,
)

REPO_ROOT = Path.cwd()
DEFAULT_ASSERTIONS_DIR_REL = Path("assertions") / "accepted"
DEFAULT_BACKLOG_REL = Path("questions") / "backlog.jsonl"
DEFAULT_CLAIMS_DIR_REL = Path("claims") / "accepted"

VALID_VERDICTS = ("established", "supported", "conflicting", "refuted", "insufficient")


def discover_accepted_assertion_files(assertions_dir: Path) -> list[Path]:
    """Return accepted Assertion JSON paths for both flat and `<verdict>/A####.json` layouts."""
    if not assertions_dir.is_dir():
        return []
    paths: list[Path] = []
    for path in assertions_dir.rglob("*.json"):
        if not path.is_file() or path.name.startswith("."):
            continue
        paths.append(path)
    paths.sort(key=lambda p: (p.stem, str(p)))
    return paths


def _extract_assertion_claim_ids(assertion: dict[str, Any]) -> list[str]:
    """Extract referenced claim IDs from `argument`, `based_on_claims`, or `evidence`."""
    claim_ids: list[str] = []
    seen: set[str] = set()

    def _add(raw: Any) -> None:
        if isinstance(raw, str):
            cid = raw.strip()
            if cid and cid not in seen:
                seen.add(cid)
                claim_ids.append(cid)
        elif isinstance(raw, dict):
            cid_val = raw.get("claim_id") or raw.get("id")
            if isinstance(cid_val, str):
                cid = cid_val.strip()
                if cid and cid not in seen:
                    seen.add(cid)
                    claim_ids.append(cid)

    for field in ("argument", "based_on_claims", "evidence"):
        items = assertion.get(field)
        if isinstance(items, list):
            for item in items:
                _add(item)
    return claim_ids


def _extract_curies_from_backlog_row(row: dict[str, Any] | None) -> set[str]:
    if not isinstance(row, dict):
        return set()
    raw_entities = row.get("target_entities")
    if not isinstance(raw_entities, list):
        return set()
    curies: set[str] = set()
    for ent in raw_entities:
        if isinstance(ent, dict):
            val = ent.get("curie")
            if isinstance(val, str) and val.strip():
                curies.add(val.strip())
    return curies


def _load_claim_curies_cached(
    claim_id: str,
    claims_dir: Path,
    cache: dict[str, frozenset[str]],
) -> frozenset[str]:
    if claim_id in cache:
        return cache[claim_id]
    cpath = claims_dir / f"{claim_id}.json"
    if not cpath.is_file():
        cache[claim_id] = frozenset()
        return cache[claim_id]
    try:
        data = json.loads(cpath.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        cache[claim_id] = frozenset()
        return cache[claim_id]
    if not isinstance(data, dict):
        cache[claim_id] = frozenset()
        return cache[claim_id]
    cache[claim_id] = frozenset(_extract_claim_curies(data))
    return cache[claim_id]


def collect_assertion_specific_curies(
    assertion: dict[str, Any],
    *,
    backlog_row: dict[str, Any] | None = None,
    claims_dir: Path | None = None,
    claim_curie_cache: dict[str, frozenset[str]] | None = None,
) -> frozenset[str]:
    """Collect specific grounded CURIEs for an Assertion, excluding generic focal-disease CURIEs.

    Sources (in priority order):
      1. Linked `questions/backlog.jsonl` row's `target_entities` + `derivation.question_curies`.
      2. Fallback (if #1 yields no specific CURIEs): CURIEs from `related_nodes` /
         `semantic_triple` / `context` of claims referenced in `argument`,
         `based_on_claims`, or `evidence`.
    """
    curies: set[str] = set()

    curies.update(_extract_curies_from_backlog_row(backlog_row))

    deriv = assertion.get("derivation")
    if isinstance(deriv, dict):
        q_curies = deriv.get("question_curies")
        if isinstance(q_curies, list):
            for c in q_curies:
                if isinstance(c, str) and c.strip():
                    curies.add(c.strip())

    specific = curies - GENERIC_DISEASE_CURIES
    if specific:
        return frozenset(specific)

    # Fallback: derive specific CURIEs from referenced claims
    if claims_dir is not None and claims_dir.is_dir():
        cache = claim_curie_cache if claim_curie_cache is not None else {}
        fallback_curies: set[str] = set()
        for cid in _extract_assertion_claim_ids(assertion):
            fallback_curies.update(_load_claim_curies_cached(cid, claims_dir, cache))
        specific = fallback_curies - GENERIC_DISEASE_CURIES
        if specific:
            return frozenset(specific)

    return frozenset()


def _git_added_claim_paths(repo_root: Path, corpus_commit: str) -> tuple[list[str], str | None]:
    """Return paths under `claims/accepted/` added between `corpus_commit` and `HEAD`."""
    res = subprocess.run(
        [
            "git",
            "diff",
            "--name-only",
            "--diff-filter=A",
            f"{corpus_commit}..HEAD",
            "--",
            "claims/accepted/",
        ],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        err = (res.stderr or res.stdout).strip() or f"git diff exited {res.returncode}"
        return [], err
    paths = [line.strip() for line in res.stdout.splitlines() if line.strip().endswith(".json")]
    return paths, None


def _build_commit_claim_index(
    repo_root: Path,
    rel_paths: list[str],
    claim_meta_cache: dict[str, tuple[str, str | None, frozenset[str]] | None],
) -> tuple[list[tuple[str, str | None]], dict[str, list[int]]]:
    """Build `(claims_list, curie_to_claim_indices)` for a commit's newly added claims."""
    claims_list: list[tuple[str, str | None]] = []
    curie_index: dict[str, list[int]] = {}

    for rel in rel_paths:
        if rel not in claim_meta_cache:
            full_path = repo_root / rel
            if not full_path.is_file():
                claim_meta_cache[rel] = None
            else:
                try:
                    data = json.loads(full_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    claim_meta_cache[rel] = None
                else:
                    if not isinstance(data, dict):
                        claim_meta_cache[rel] = None
                    else:
                        cid = str(data.get("claim_id") or full_path.stem)
                        pmid = normalize_pmid(data.get("source_pmid"))
                        curies = frozenset(_extract_claim_curies(data))
                        claim_meta_cache[rel] = (cid, pmid, curies)

        meta = claim_meta_cache[rel]
        if meta is None:
            continue
        cid, pmid, curies = meta
        idx = len(claims_list)
        claims_list.append((cid, pmid))
        for c in curies:
            curie_index.setdefault(c, []).append(idx)

    return claims_list, curie_index


def check_assertion_staleness(
    *,
    repo_root: Path = REPO_ROOT,
    assertions_dir: Path | None = None,
    backlog_path: Path | None = None,
    claims_dir: Path | None = None,
    min_new_pmids: int = 1,
    verdict: str | None = None,
    limit: int | None = None,
) -> dict[str, Any]:
    """Evaluate accepted Assertions for newly added matching claims since `corpus_commit`."""
    root = repo_root.resolve()
    adir = assertions_dir or (root / DEFAULT_ASSERTIONS_DIR_REL)
    bpath = backlog_path or (root / DEFAULT_BACKLOG_REL)
    cdir = claims_dir or (root / DEFAULT_CLAIMS_DIR_REL)

    backlog_rows = load_backlog(bpath) if bpath.is_file() else []
    backlog_by_qid: dict[str, dict[str, Any]] = {}
    backlog_by_aid: dict[str, dict[str, Any]] = {}
    for row in backlog_rows:
        qid = row.get("question_id")
        if isinstance(qid, str) and qid.strip():
            backlog_by_qid[qid.strip()] = row
        aid = row.get("assertion_id")
        if isinstance(aid, str) and aid.strip():
            backlog_by_aid[aid.strip()] = row

    assertion_paths = discover_accepted_assertion_files(adir)
    parsed_assertions: list[dict[str, Any]] = []
    claim_curie_cache: dict[str, frozenset[str]] = {}

    for path in assertion_paths:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict):
            continue

        aid = str(data.get("assertion_id") or data.get("id") or path.stem)
        a_verdict = data.get("verdict")
        if not isinstance(a_verdict, str) or not a_verdict.strip():
            a_verdict = path.parent.name if path.parent != adir else "unknown"
        a_verdict = a_verdict.strip().lower()

        if verdict and a_verdict != verdict.strip().lower():
            continue

        deriv = data.get("derivation")
        corpus_commit_raw = (
            deriv.get("corpus_commit")
            if isinstance(deriv, dict) and deriv.get("corpus_commit")
            else data.get("corpus_commit")
        )
        corpus_commit = corpus_commit_raw.strip() if isinstance(corpus_commit_raw, str) else None

        explicit_qid = data.get("question_id")
        qid = explicit_qid.strip() if isinstance(explicit_qid, str) and explicit_qid.strip() else None
        backlog_row = backlog_by_qid.get(qid) if qid else backlog_by_aid.get(aid)
        if qid is None and backlog_row is not None:
            bqid = backlog_row.get("question_id")
            if isinstance(bqid, str) and bqid.strip():
                qid = bqid.strip()

        specific_curies = collect_assertion_specific_curies(
            data,
            backlog_row=backlog_row,
            claims_dir=cdir,
            claim_curie_cache=claim_curie_cache,
        )

        parsed_assertions.append(
            {
                "assertion_id": aid,
                "verdict": a_verdict,
                "question_id": qid,
                "corpus_commit": corpus_commit,
                "question": str(data.get("question") or "").strip(),
                "specific_curies": specific_curies,
            }
        )

    # Cache git diff + inverted CURIE index per unique corpus_commit
    unique_commits = sorted({a["corpus_commit"] for a in parsed_assertions if a["corpus_commit"]})
    commit_indices: dict[str, tuple[list[tuple[str, str | None]], dict[str, list[int]]]] = {}
    claim_meta_cache: dict[str, tuple[str, str | None, frozenset[str]] | None] = {}
    commit_errors: dict[str, str] = {}

    for commit in unique_commits:
        rel_paths, err = _git_added_claim_paths(root, commit)
        if err is not None:
            commit_errors[commit] = err
            commit_indices[commit] = ([], {})
        else:
            commit_indices[commit] = _build_commit_claim_index(root, rel_paths, claim_meta_cache)

    results: list[dict[str, Any]] = []
    for item in parsed_assertions:
        commit = item["corpus_commit"]
        specific_curies: frozenset[str] = item["specific_curies"]

        new_claim_ids: list[str] = []
        new_pmids_set: set[str] = set()

        if commit and specific_curies and commit in commit_indices:
            claims_list, curie_index = commit_indices[commit]
            min_matches = 2 if len(specific_curies) >= 2 else 1

            if min_matches == 1:
                only_curie = next(iter(specific_curies))
                matched_indices = curie_index.get(only_curie, [])
            else:
                counts: Counter[int] = Counter()
                for curie in specific_curies:
                    for idx in curie_index.get(curie, ()):
                        counts[idx] += 1
                matched_indices = [idx for idx, cnt in counts.items() if cnt >= min_matches]

            seen_cids: set[str] = set()
            for idx in matched_indices:
                cid, pmid = claims_list[idx]
                if cid not in seen_cids:
                    seen_cids.add(cid)
                    new_claim_ids.append(cid)
                if pmid:
                    new_pmids_set.add(pmid)

        new_claim_ids.sort()
        new_pmids = sorted(new_pmids_set)
        new_claim_count = len(new_claim_ids)
        new_pmid_count = len(new_pmids)

        if new_pmid_count >= min_new_pmids:
            results.append(
                {
                    "assertion_id": item["assertion_id"],
                    "verdict": item["verdict"],
                    "question_id": item["question_id"],
                    "corpus_commit": commit,
                    "specific_curies": sorted(specific_curies),
                    "new_pmid_count": new_pmid_count,
                    "new_claim_count": new_claim_count,
                    "new_pmids": new_pmids,
                    "new_claim_ids": new_claim_ids,
                    "question": item["question"],
                }
            )

    results.sort(key=lambda r: (-r["new_pmid_count"], -r["new_claim_count"], str(r["assertion_id"])))
    total_stale = len(results)
    if limit is not None and limit >= 0:
        results = results[:limit]

    return {
        "repo_root": str(root),
        "assertions_scanned": len(parsed_assertions),
        "unique_corpus_commits": len(unique_commits),
        "commit_errors": commit_errors,
        "min_new_pmids": min_new_pmids,
        "verdict_filter": verdict,
        "stale_count": total_stale,
        "returned_count": len(results),
        "results": results,
    }


def format_staleness_table(report: dict[str, Any]) -> str:
    """Format a staleness report as a crisp ranked plain-text table."""
    lines: list[str] = []
    verdict_note = f", verdict={report['verdict_filter']}" if report.get("verdict_filter") else ""
    lines.append(
        f"Assertion Staleness Report: {report['stale_count']} stale / "
        f"{report['assertions_scanned']} scanned "
        f"({report['unique_corpus_commits']} unique corpus_commit(s), "
        f"min_new_pmids={report['min_new_pmids']}{verdict_note})"
    )
    if report.get("commit_errors"):
        for c, err in sorted(report["commit_errors"].items()):
            lines.append(f"  WARN: commit {c[:10]}: {err}")

    rows = report.get("results") or []
    if not rows:
        lines.append("No stale assertions matching criteria.")
        return "\n".join(lines)

    header = (
        f"{'Assertion':<10} {'Verdict':<12} {'QuestionID':<12} "
        f"{'NewPMIDs':>8} {'NewClaims':>9} {'Commit':<10} Question"
    )
    lines.append(header)
    lines.append("-" * len(header) + "-" * 30)
    for r in rows:
        aid = str(r.get("assertion_id") or "")
        verdict = str(r.get("verdict") or "")
        qid = str(r.get("question_id") or "-")
        npmids = int(r.get("new_pmid_count") or 0)
        nclaims = int(r.get("new_claim_count") or 0)
        commit_short = str(r.get("corpus_commit") or "-")[:10]
        q_text = str(r.get("question") or "")
        if len(q_text) > 72:
            q_text = q_text[:69].rstrip() + "..."
        lines.append(
            f"{aid:<10} {verdict:<12} {qid:<12} "
            f"{npmids:>8} {nclaims:>9} {commit_short:<10} {q_text}"
        )
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Detect accepted Assertions with new matching claims since their corpus_commit."
    )
    parser.add_argument("--repo-root", type=Path, default=None, help="Repository root path")
    parser.add_argument(
        "--min-new-pmids",
        type=int,
        default=1,
        help="Minimum number of new distinct PMIDs required to report an Assertion (default: 1)",
    )
    parser.add_argument(
        "--verdict",
        default=None,
        choices=list(VALID_VERDICTS),
        help="Optional verdict filter (e.g. insufficient)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Maximum number of stale Assertions to output",
    )
    parser.add_argument(
        "--json",
        dest="as_json",
        action="store_true",
        help="Output machine-readable JSON including new_claim_ids and new_pmids",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    report = check_assertion_staleness(
        repo_root=args.repo_root.resolve() if args.repo_root else find_repo_root(),
        min_new_pmids=args.min_new_pmids,
        verdict=args.verdict,
        limit=args.limit,
    )
    if args.as_json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(format_staleness_table(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
