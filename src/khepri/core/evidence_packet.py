"""Emit selected accepted claims and same-publication context at a Git revision.

Read-only. No inference, ranking, synthesis or automatic study grouping.
Usage: ``uv run khepri evidence-packet --rev HEAD C0001 C0002``
"""
from __future__ import annotations

import argparse
import json
import subprocess
import tarfile
from pathlib import Path
from typing import Any

from khepri.config import find_repo_root


def publication_keys(record: dict[str, Any]) -> set[str]:
    return {
        value.strip().casefold()
        for field in ("source_pmid", "source_doi")
        if (value := record.get(field)) and value.strip()
    }


def packet(rev: str, ids: list[str], *, repo_root: Path | None = None) -> dict[str, Any]:
    root = repo_root.resolve() if repo_root else find_repo_root()
    commit = subprocess.check_output(
        ["git", "rev-parse", "--verify", "--end-of-options", f"{rev}^{{commit}}"],
        cwd=root,
        text=True,
    ).strip()
    records: dict[str, dict[str, Any]] = {}
    with subprocess.Popen(
        ["git", "archive", commit, "claims/accepted"],
        cwd=root,
        stdout=subprocess.PIPE,
    ) as git:
        assert git.stdout is not None
        with tarfile.open(fileobj=git.stdout, mode="r|") as archive:
            for item in archive:
                if not item.name.endswith(".json"):
                    continue
                if not item.isfile():
                    raise ValueError(f"not a regular claim: {item.name}")
                stream = archive.extractfile(item)
                if stream is None:
                    raise ValueError(item.name)
                record = json.load(stream)
                key = record["claim_id"]
                if key in records or item.name != f"claims/accepted/{key}.json" or record["status"] != "accepted":
                    raise ValueError(f"invalid accepted claim: {item.name}")
                records[key] = record
        if git.wait():
            raise ValueError("incomplete git archive")
    requested = set(ids)
    if missing := requested.difference(records):
        raise ValueError(f"missing accepted claims: {sorted(missing)}")
    sources = set().union(*(publication_keys(records[k]) for k in requested))
    selected = [
        records[k]
        for k in sorted(records)
        if k in requested or sources.intersection(publication_keys(records[k]))
    ]
    return {"revision": commit, "requested": sorted(requested), "claims": selected}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="khepri evidence-packet", description=__doc__)
    parser.add_argument("--rev", required=True)
    parser.add_argument("--repo-root", type=Path, default=None)
    parser.add_argument("ids", nargs="+")
    ns = parser.parse_args(argv)
    try:
        print(json.dumps(packet(ns.rev, ns.ids, repo_root=ns.repo_root), sort_keys=True, ensure_ascii=False))
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError, tarfile.TarError) as exc:
        parser.error(str(exc))
    return 0
