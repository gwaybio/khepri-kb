"""Claim folder invariant checks and governance validation runner."""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

PENDING_RE = re.compile(r"^pending_([0-9a-f]{8})\.json$")
ACCEPTED_RE = re.compile(r"^C\d{4,}\.json$")
REJECTED_RE = re.compile(r"^R\d{4,}\.json$")
PENDING_STATUSES = ("pending", "under_verification", "verified")

# folder -> (filename pattern, allowed statuses, required?)
FOLDER_SPECS = (
    ("pending", PENDING_RE, PENDING_STATUSES, True),
    ("secondary", PENDING_RE, PENDING_STATUSES, False),
    ("accepted", ACCEPTED_RE, ("accepted",), True),
    ("rejected", REJECTED_RE, ("rejected",), True),
)


def _tier_errors(folder: str, rel: str, data: dict[str, Any]) -> list[str]:
    tier = data.get("source_tier")
    if folder == "pending" and tier == "secondary":
        return [f"{rel}: source_tier is 'secondary'; secondary claims belong in claims/secondary/"]
    if folder == "secondary" and tier != "secondary":
        return [f"{rel}: source_tier is {tier!r}, must be 'secondary' in claims/secondary/"]
    if folder == "accepted" and tier == "secondary":
        return [f"{rel}: a secondary claim cannot be accepted"]
    return []


def check_claim_folders(repo_root: Path) -> tuple[bool, list[str], dict[str, int]]:
    """Verify cross-folder invariants across claims/{pending,secondary,accepted,rejected}.

    claims/secondary/ holds review-sourced secondary leads (``source_tier: secondary``); it is
    optional so repositories scaffolded before it existed still validate.
    """
    errors: list[str] = []
    counts = {folder: 0 for folder, *_ in FOLDER_SPECS}
    seen_ids: dict[str, str] = {}

    for folder, pat, statuses, required in FOLDER_SPECS:
        d = repo_root / "claims" / folder
        if not d.is_dir():
            if required:
                errors.append(f"Missing folder: claims/{folder}")
            continue
        for f in sorted(d.glob("*.json")):
            counts[folder] += 1
            rel = f"claims/{folder}/{f.name}"
            m = pat.match(f.name)
            if not m:
                errors.append(f"{rel}: filename violates naming convention")
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                errors.append(f"{rel}: invalid JSON ({exc})")
                continue
            if data.get("status") not in statuses:
                errors.append(f"{rel}: status={data.get('status')!r} not in {list(statuses)}")
            if folder in ("pending", "secondary"):
                if data.get("claim_id") is not None:
                    errors.append(f"{rel}: claim_id must be null before curation")
                if m and data.get("pending_id") != m.group(1):
                    errors.append(f"{rel}: pending_id {data.get('pending_id')!r} does not match the file name")
            errors.extend(_tier_errors(folder, rel, data))
            cid = data.get("claim_id") or data.get("pending_id")
            if cid:
                prev = seen_ids.get(str(cid))
                if prev:
                    errors.append(f"Duplicate ID {cid!r} in {prev} and {rel}")
                else:
                    seen_ids[str(cid)] = rel

    return (len(errors) == 0), errors, counts


def run_repo_validation(repo_root: Path, files: list[Path] | None = None) -> dict[str, Any]:
    """Run folder invariants plus the repo's governance claim validator (if present).

    ``files`` limits the claim validator to those claim files (CI passes only the changed ones);
    folder invariants always cover every claim folder.
    """
    ok_folders, folder_errors, counts = check_claim_folders(repo_root)
    results: dict[str, Any] = {
        "folders_ok": ok_folders,
        "folder_errors": folder_errors,
        "counts": counts,
        "validator_ok": True,
        "validator_output": "",
    }
    validator_script = (
        repo_root / "scientific-governance" / "claim-validation-harness" / "claim_validator.py"
    )
    if validator_script.is_file():
        res = subprocess.run(
            [sys.executable, str(validator_script), *(["--files", *map(str, files)] if files else [])],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
        results["validator_ok"] = res.returncode == 0
        results["validator_output"] = (res.stdout + "\n" + res.stderr).strip()
    results["ok"] = bool(results["folders_ok"] and results["validator_ok"])
    return results
