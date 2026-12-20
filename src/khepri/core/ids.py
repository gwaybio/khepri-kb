"""Claim ID lifecycle: pending_<8hex> -> C#### (accepted) / R#### (rejected), backend-independent.

1. Extraction   - the extractor writes a claim with an 8-char hex ``pending_id``; no counter moves.
2. Acceptance   - ``accept_claim()`` assigns the next C#### from a local, flock-guarded counter and
                  moves the file to claims/accepted/C####.json.
3. Rejection    - ``reject_claim()`` assigns the next R#### from a separate counter (R#### never
                  consumes C####) and moves the file to claims/rejected/R####.json.
4. Resurrection - ``resurrect_claim()`` moves an R#### claim back to pending with a fresh pending_id;
                  the claim accepted later carries ``resurrected_from``.

The counter and its lock live under ``<git-common-dir>`` so every git worktree shares one lock and one
counter, with no graph database involved (Neo4j and LadybugDB repositories work the same way). Under
the lock the counter is floored to the highest C####/R#### in the claim folders (and on ``origin/main``
when the repo has one), so IDs never collide or go backwards. Outside a git repo it lives in ``claims/``.
"""
from __future__ import annotations

import fcntl
import json
import os
import re
import secrets
import subprocess
import threading
from datetime import date
from pathlib import Path
from typing import Any

_PENDING_PREFIX = "pending_"
_ID_RE = re.compile(r"(C|R)(\d{4,})")
_THREAD_LOCK = threading.Lock()
COUNTER_NAMES = ("claim_id", "rejection_id")


def generate_pending_id() -> str:
    """Return an 8-char lowercase hex string for a new pending claim."""
    return secrets.token_hex(4)


def pending_filename(pending_id: str, repo_root: Path) -> Path:
    pid = pending_id[len(_PENDING_PREFIX):] if pending_id.startswith(_PENDING_PREFIX) else pending_id
    return repo_root / "claims" / "pending" / f"{_PENDING_PREFIX}{pid}.json"


def secondary_filename(pending_id: str, repo_root: Path) -> Path:
    """Path of a review-sourced secondary claim in claims/secondary/."""
    return repo_root / "claims" / "secondary" / pending_filename(pending_id, repo_root).name


def _find_pending(pending_id: str, repo_root: Path) -> Path:
    """Locate a not-yet-curated claim in claims/pending/ or claims/secondary/."""
    for candidate in (pending_filename(pending_id, repo_root), secondary_filename(pending_id, repo_root)):
        if candidate.exists():
            return candidate
    raise FileNotFoundError(
        f"Pending claim not found: {pending_filename(pending_id, repo_root)} "
        f"(or {secondary_filename(pending_id, repo_root)})"
    )


def format_claim_id(prefix: str, value: int) -> str:
    """Format a positive integer counter value as '<prefix><4+ zero-padded digits>'."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"Counter value must be a positive integer, got {value!r}")
    return f"{prefix}{value:04d}"


# ── local counter ─────────────────────────────────────────────────────────────

def _git(repo_root: Path, *args: str) -> str | None:
    try:
        res = subprocess.run(["git", "-C", str(repo_root), *args], capture_output=True, text=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return None
    return res.stdout


def counter_paths(repo_root: Path) -> tuple[Path, Path]:
    """(counter JSON, lock file): shared by all worktrees under <git-common-dir>, else under claims/."""
    out = _git(repo_root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if out and out.strip():
        base, stem = Path(out.strip()), "khepri-claim-counters"
    else:
        base, stem = repo_root / "claims", ".khepri-claim-counters"
    return base / f"{stem}.json", base / f"{stem}.lock"


def _record_id(top: dict[str, int], value: object) -> None:
    m = _ID_RE.fullmatch(value) if isinstance(value, str) else None
    if m:
        key = "claim_id" if m.group(1) == "C" else "rejection_id"
        top[key] = max(top[key], int(m.group(2)))


def counter_floor(repo_root: Path) -> dict[str, int]:
    """Highest C####+ and R####+ in the claim folders and on origin/main (file names and claim fields)."""
    top = {"claim_id": 0, "rejection_id": 0}
    claims = repo_root / "claims"
    for folder in ("accepted", "rejected"):
        d = claims / folder
        if d.is_dir():
            for entry in os.scandir(d):
                if entry.name.endswith(".json"):
                    _record_id(top, entry.name[:-5])
    for folder in ("pending", "secondary"):
        d = claims / folder
        if not d.is_dir():
            continue
        for entry in os.scandir(d):
            if not entry.name.endswith((".json", ".lock")):
                continue
            try:
                data = json.loads(Path(entry.path).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(data, dict):
                _record_id(top, data.get("claim_id"))
                _record_id(top, data.get("resurrected_from"))
    listed = _git(repo_root, "ls-tree", "--name-only", "origin/main", "claims/accepted/", "claims/rejected/")
    for line in (listed or "").splitlines():
        if line.endswith(".json"):
            _record_id(top, line.rsplit("/", 1)[-1][:-5])
    return top


def _read_counters(path: Path) -> dict[str, int]:
    if not path.exists():
        return {"claim_id": 0, "rejection_id": 0}
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Counter file {path} must contain a JSON object")
    out: dict[str, int] = {}
    for key in COUNTER_NAMES:
        val = raw.get(key, 0)
        if isinstance(val, bool) or not isinstance(val, int) or val < 0:
            raise ValueError(f"Counter '{key}' must be a non-negative integer, got {val!r}")
        out[key] = val
    return out


def _write_counters(path: Path, data: dict[str, int]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(data, indent=2, sort_keys=True) + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def next_counter(repo_root: Path, counter_name: str, prefix: str) -> str:
    """Atomically increment a local flock-guarded counter (floored to existing IDs) and format it."""
    if counter_name not in COUNTER_NAMES:
        raise ValueError(f"Unknown counter name: {counter_name!r}")
    counter_path, lock_path = counter_paths(repo_root)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with _THREAD_LOCK, open(lock_path, "a+", encoding="utf-8") as lock_fh:
        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
        try:
            stored = _read_counters(counter_path)
            floor = counter_floor(repo_root)
            updated = {k: max(stored[k], floor[k]) for k in COUNTER_NAMES}
            updated[counter_name] += 1
            _write_counters(counter_path, updated)
            value = updated[counter_name]
        finally:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
    return format_claim_id(prefix, value)


def reserve_claim_id(repo_root: Path) -> str:
    """Reserve the next C#### ID (prefer ``accept_claim``, which also moves the file)."""
    return next_counter(repo_root, "claim_id", "C")


def reserve_rejection_id(repo_root: Path) -> str:
    """Reserve the next R#### ID (prefer ``reject_claim``, which also moves the file)."""
    return next_counter(repo_root, "rejection_id", "R")


# ── claim lifecycle ───────────────────────────────────────────────────────────

def _today(value: str | None) -> str:
    return value or date.today().isoformat()


def accept_claim(
    pending_id: str,
    session: Any = None,  # backward compatible; the counter no longer needs a database
    curated_by: str = "curator",
    curation_date: str | None = None,
    repo_root: Path | None = None,
) -> str:
    """Assign the next C####, append an ``accepted`` event, and move the claim to claims/accepted/.

    The pending file is first renamed to a lock name (atomic on POSIX), so a competing call for the
    same pending_id fails before any record is written. Refuses a ``source_tier: secondary`` claim
    before any counter moves. A human acceptor turns ``text_mining_agent`` into
    ``manual_validation_of_automated_agent``.
    """
    _ = session
    root = (repo_root or Path.cwd()).resolve()
    src = _find_pending(pending_id, root)
    lock = src.with_suffix(".lock")
    os.rename(src, lock)
    try:
        claim = json.loads(lock.read_text(encoding="utf-8"))
        if claim.get("source_tier") == "secondary":
            raise ValueError(
                f"Cannot accept pending claim {pending_id}: source_tier is 'secondary' "
                "(it restates a cited paper; extract from the primary paper instead)"
            )
        cid = next_counter(root, "claim_id", "C")
        claim["claim_id"] = cid
        claim["status"] = "accepted"
        claim["pending_id"] = None
        claim["curation_history"] = list(claim.get("curation_history") or []) + [
            {"event": "accepted", "date": _today(curation_date), "agent": curated_by}
        ]
        if curated_by == "human" and claim.get("agent_type") == "text_mining_agent":
            claim["agent_type"] = "manual_validation_of_automated_agent"
        dest = root / "claims" / "accepted" / f"{cid}.json"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(claim, indent=2) + "\n", encoding="utf-8")
        lock.unlink()
    except Exception:
        os.rename(lock, src)
        raise
    return cid


def reject_claim(
    pending_id: str,
    session: Any = None,  # backward compatible
    rejection_class: str = "",
    reason: str = "",
    curated_by: str = "curator",
    curation_date: str | None = None,
    repo_root: Path | None = None,
) -> str:
    """Assign the next R####, append a ``rejected`` event, and move the claim to claims/rejected/."""
    _ = session
    if rejection_class not in ("structural", "biological"):
        raise ValueError(f"rejection_class must be 'structural' or 'biological', got {rejection_class!r}")
    root = (repo_root or Path.cwd()).resolve()
    src = _find_pending(pending_id, root)
    lock = src.with_suffix(".lock")
    os.rename(src, lock)
    try:
        claim = json.loads(lock.read_text(encoding="utf-8"))
        rid = next_counter(root, "rejection_id", "R")
        claim["claim_id"] = rid
        claim["status"] = "rejected"
        claim["pending_id"] = None
        event: dict[str, str] = {
            "event": "rejected",
            "date": _today(curation_date),
            "agent": curated_by,
            "rejection_class": rejection_class,
        }
        if reason:
            event["reason"] = reason
        claim["curation_history"] = list(claim.get("curation_history") or []) + [event]
        dest = root / "claims" / "rejected" / f"{rid}.json"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(claim, indent=2) + "\n", encoding="utf-8")
        lock.unlink()
    except Exception:
        os.rename(lock, src)
        raise
    return rid


def resurrect_claim(
    rejected_id: str,
    reason: str,
    curated_by: str = "curator",
    curation_date: str | None = None,
    repo_root: Path | None = None,
) -> str:
    """Move a rejected R#### claim back to pending with a fresh pending_id; returns the new pending_id.

    Sets ``resurrected_from``, clears ``claim_id``, resets status to pending, and appends a
    ``resurrected`` event; the reason is required and should cite the new paper.
    """
    if not str(reason or "").strip():
        raise ValueError("a resurrected event needs a reason (cite the new paper)")
    root = (repo_root or Path.cwd()).resolve()
    src = root / "claims" / "rejected" / f"{rejected_id}.json"
    if not src.exists():
        raise FileNotFoundError(f"Rejected claim not found: {src}")
    claim = json.loads(src.read_text(encoding="utf-8"))
    new_id = generate_pending_id()
    claim["pending_id"] = new_id
    claim["resurrected_from"] = rejected_id
    claim["claim_id"] = None
    claim["status"] = "pending"
    claim["curation_history"] = list(claim.get("curation_history") or []) + [
        {"event": "resurrected", "date": _today(curation_date), "agent": curated_by, "reason": reason}
    ]
    dest = pending_filename(new_id, root)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(claim, indent=2) + "\n", encoding="utf-8")
    src.unlink()
    return new_id
