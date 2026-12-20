"""Close open extractor paper issues whose claims are all accepted and built into the live graph.

A paper issue stays open until every claim from the paper is curated (none left in claims/pending/)
and written to the live Neo4j graph. After a live ``khepri build-graph --apply`` commits, this closes
the extractor's ``[TAG] ... PMID:<n>`` issues whose PMIDs were built, have at least one accepted claim
and nothing pending, with a ``[<graph builder>] STATUS: CLOSED`` comment (no ``@`` handles).

It never closes issues with another title tag, never closes an issue with a claim still pending,
and never runs on dry runs, ``--check``, or builds against a scratch instance.

    uv run khepri close-graphed-issues            # dry run
    uv run khepri close-graphed-issues --apply
"""
from __future__ import annotations

import json
import re
import subprocess
from collections import Counter
from pathlib import Path
from typing import Any

from khepri.config import KhepriConfig

_PMID_RE = re.compile(r"PMID[:\s]*(\d{6,9})", re.IGNORECASE)
_BARE_PMID_RE = re.compile(r"(\d{6,9})")


def _norm_pmid(val: object) -> str | None:
    m = _BARE_PMID_RE.search(str(val)) if val else None
    return m.group(1) if m else None


def scan_claim_pmids(root: Path) -> tuple[Counter[str], set[str]]:
    """(accepted claim count per bare PMID, PMIDs with a claim still in claims/pending/)."""
    accepted: Counter[str] = Counter()
    pending: set[str] = set()
    for folder, sink in (("accepted", None), ("pending", pending)):
        for p in sorted((root / "claims" / folder).glob("*.json")):
            try:
                pm = _norm_pmid(json.loads(p.read_text(encoding="utf-8")).get("source_pmid"))
            except (ValueError, AttributeError):
                continue
            if not pm:
                continue
            if sink is None:
                accepted[pm] += 1
            else:
                sink.add(pm)
    return accepted, pending


def select_closable_issues(
    open_issues: list[dict[str, Any]],
    accepted_counts: Counter[str],
    pending_pmids: set[str],
    *,
    tag: str,
    built_pmids: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Open ``[tag]`` issues whose PMID is built (if given), has >= 1 accepted and 0 pending claims."""
    prefix = f"[{tag}]"
    closable: list[dict[str, Any]] = []
    for iss in sorted(open_issues, key=lambda x: int(x["number"])):
        title = str(iss.get("title") or "")
        m = _PMID_RE.search(title) if title.startswith(prefix) else None
        if not m:
            continue
        pmid = m.group(1)
        if built_pmids is not None and pmid not in built_pmids:
            continue
        count = accepted_counts.get(pmid, 0)
        if count < 1 or pmid in pending_pmids:
            continue
        closable.append({"number": int(iss["number"]), "pmid": pmid, "accepted_count": count, "title": title})
    return closable


def _git_short_sha(root: Path) -> str:
    res = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=root, capture_output=True, text=True, check=False)
    return res.stdout.strip() or "unknown"


def fetch_open_issues(root: Path, limit: int = 10000) -> list[dict[str, Any]]:
    res = subprocess.run(
        ["gh", "issue", "list", "--state", "open", "--limit", str(limit), "--json", "number,title"],
        cwd=root, capture_output=True, text=True, check=True,
    )
    return json.loads(res.stdout)


def close_issue(number: int, comment: str, root: Path) -> None:
    subprocess.run(
        ["gh", "issue", "close", str(number), "--comment", comment],
        cwd=root, capture_output=True, text=True, check=True,
    )


def close_graphed_issues(
    root: Path,
    cfg: KhepriConfig,
    *,
    built_pmids: set[str] | None = None,
    apply: bool = False,
    commit_sha: str | None = None,
    open_issues: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Find and (with ``apply``) close extractor paper issues whose claims are all accepted and graphed."""
    accepted, pending = scan_claim_pmids(root)
    issues = open_issues if open_issues is not None else fetch_open_issues(root)
    closable = select_closable_issues(
        issues, accepted, pending, tag=cfg.agent("extractor").tag, built_pmids=built_pmids
    )
    sha = commit_sha or _git_short_sha(root)
    builder = cfg.agent("graph_builder").name
    closed: list[int] = []
    errors: list[dict[str, Any]] = []
    if apply:
        for item in closable:
            comment = (
                f"[{builder}] STATUS: CLOSED — All {item['accepted_count']} accepted claim(s) for "
                f"PMID:{item['pmid']} are now in the live knowledge graph (commit {sha})."
            )
            try:
                close_issue(item["number"], comment, root)
                closed.append(item["number"])
            except Exception as exc:  # noqa: BLE001 - report and continue with the next issue
                errors.append({"number": item["number"], "pmid": item["pmid"], "error": str(exc)})
    return {
        "mode": "apply" if apply else "dry_run",
        "commit_sha": sha,
        "eligible": len(closable),
        "closed_count": len(closed),
        "closed_issues": closed,
        "errors": errors,
        "candidates": closable,
    }
