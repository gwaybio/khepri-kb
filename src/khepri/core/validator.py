"""Claim folder invariant checks and governance validation runner."""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

PENDING_RE = re.compile(r"^pending_[0-9a-f]{8}\.json$")
ACCEPTED_RE = re.compile(r"^C\d{4,}\.json$")
REJECTED_RE = re.compile(r"^R\d{4,}\.json$")


def check_claim_folders(repo_root: Path) -> tuple[bool, list[str], dict[str, int]]:
    """Verify cross-folder invariants across claims/{pending,accepted,rejected}."""
    errors: list[str] = []
    counts = {"pending": 0, "accepted": 0, "rejected": 0}
    seen_ids: dict[str, str] = {}

    specs = (
        ("pending", PENDING_RE, "pending"),
        ("accepted", ACCEPTED_RE, "accepted"),
        ("rejected", REJECTED_RE, "rejected"),
    )
    for folder, pat, expected_status in specs:
        d = repo_root / "claims" / folder
        if not d.is_dir():
            errors.append(f"Missing folder: claims/{folder}")
            continue
        for f in sorted(d.glob("*.json")):
            counts[folder] += 1
            if not pat.match(f.name):
                errors.append(f"claims/{folder}/{f.name}: filename violates naming convention")
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                errors.append(f"claims/{folder}/{f.name}: invalid JSON ({exc})")
                continue
            if data.get("status") != expected_status:
                errors.append(
                    f"claims/{folder}/{f.name}: status={data.get('status')!r} != {expected_status!r}"
                )
            cid = data.get("claim_id") or data.get("pending_id")
            if cid:
                prev = seen_ids.get(str(cid))
                if prev:
                    errors.append(f"Duplicate ID {cid!r} in {prev} and claims/{folder}/{f.name}")
                else:
                    seen_ids[str(cid)] = f"claims/{folder}/{f.name}"

    return (len(errors) == 0), errors, counts


def run_repo_validation(repo_root: Path) -> dict[str, Any]:
    """Run folder invariants plus the repo's governance claim validator (if present)."""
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
            [sys.executable, str(validator_script)],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
        results["validator_ok"] = res.returncode == 0
        results["validator_output"] = (res.stdout + "\n" + res.stderr).strip()
    results["ok"] = bool(results["folders_ok"] and results["validator_ok"])
    return results
