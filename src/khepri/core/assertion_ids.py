"""Atomic software-assigned Assertion ID allocator and lifecycle helper.

Assigns ``pending_<8hex>`` on proposal, ``A0001+`` on acceptance (routed into
``assertions/accepted/<verdict>/A####.json``), and ``AR0001+`` on rejection,
recording every lifecycle transition in ``curation_history`` with a cross-worktree
``flock`` lock and monotonic counter.
"""
from __future__ import annotations

import argparse
import fcntl
import importlib.util
import json
import os
import re
import subprocess
import sys
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from khepri.config import find_repo_root, load_config

ACCEPTED_ID_RE = re.compile(r"^A(\d{4,})$")
REJECTED_ID_RE = re.compile(r"^AR(\d{4,})$")

COUNTER_FILE: Path | None = None
LOCK_FILENAME = "khepri_assertion_id.lock"
COUNTER_FILENAME = "khepri_assertion_counters.json"
_THREAD_LOCK = threading.Lock()


def _today_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _load_validator(repo_root: Path) -> Any:
    p = repo_root / "scientific-governance" / "claim-validation-harness" / "assertion_validator.py"
    if not p.is_file():
        from khepri.templates import STATIC_DIR

        p = STATIC_DIR / "claim-validation-harness" / "assertion_validator.py"
    spec = importlib.util.spec_from_file_location("khepri_assertion_validator", p)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _is_within(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _git_common_dir(repo_root: Path) -> Path | None:
    try:
        res = subprocess.run(
            ["git", "-C", str(repo_root), "rev-parse", "--path-format=absolute", "--git-common-dir"],
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    out = res.stdout.strip()
    return Path(out) if out else None


def _resolve_counter_paths(assertions_dir: Path, repo_root: Path | None) -> tuple[Path, Path]:
    if COUNTER_FILE is not None:
        cp = Path(COUNTER_FILE)
        return cp, cp.with_suffix(".lock")
    if repo_root is not None and _is_within(assertions_dir, repo_root):
        common = _git_common_dir(repo_root)
        if common is None:
            common = repo_root / ".git"
        return common / COUNTER_FILENAME, common / LOCK_FILENAME
    return assertions_dir / f".{COUNTER_FILENAME}", assertions_dir / f".{LOCK_FILENAME}"


def _read_counters(counter_path: Path) -> dict[str, int]:
    if not counter_path.exists():
        return {"A": 0, "AR": 0}
    raw = json.loads(counter_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Counter file {counter_path} must contain a JSON object")
    out: dict[str, int] = {}
    for key in ("A", "AR"):
        val = raw.get(key, 0)
        if isinstance(val, bool) or not isinstance(val, int) or val < 0:
            raise ValueError(f"Counter '{key}' must be a non-negative integer, got {val!r}")
        out[key] = val
    return out


def _write_counters(counter_path: Path, data: dict[str, int]) -> None:
    counter_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = counter_path.with_name(f".{counter_path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    payload = json.dumps(data, indent=2, sort_keys=True) + "\n"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(payload)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, counter_path)


def _scan_max_id(prefix: str, folder: Path, repo_root: Path | None = None) -> int:
    pattern = ACCEPTED_ID_RE if prefix == "A" else REJECTED_ID_RE
    max_num = 0
    if folder.is_dir():
        for f in folder.rglob(f"{prefix}*.json"):
            m = pattern.match(f.stem)
            if m:
                max_num = max(max_num, int(m.group(1)))

    if repo_root is not None and (repo_root / ".git").exists():
        rel = f"assertions/{folder.name}"
        try:
            out = subprocess.check_output(
                ["git", "ls-tree", "-r", "--name-only", "origin/main", rel + "/"],
                cwd=repo_root,
                stderr=subprocess.DEVNULL,
            ).decode("utf-8")
            for line in out.splitlines():
                m = pattern.match(Path(line).stem)
                if m:
                    max_num = max(max_num, int(m.group(1)))
        except Exception:
            pass
    return max_num


def reserve_next_id(prefix: str, *, assertions_dir: Path, repo_root: Path | None = None) -> str:
    """Atomically reserve the next A#### or AR#### ID using a shared cross-worktree lock & counter."""
    if prefix not in ("A", "AR"):
        raise ValueError(f"Unsupported prefix '{prefix}'; expected 'A' or 'AR'.")
    sub = "accepted" if prefix == "A" else "rejected"
    target_dir = assertions_dir / sub
    target_dir.mkdir(parents=True, exist_ok=True)

    effective_repo_root = repo_root if (repo_root is not None and _is_within(assertions_dir, repo_root)) else None
    counter_path, lock_path = _resolve_counter_paths(assertions_dir, repo_root)
    lock_path.parent.mkdir(parents=True, exist_ok=True)

    with _THREAD_LOCK:
        with open(lock_path, "a+", encoding="utf-8") as lf:
            fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
            try:
                stored = _read_counters(counter_path)
                scan_max = _scan_max_id(prefix, target_dir, repo_root=effective_repo_root)
                next_num = max(stored[prefix], scan_max) + 1
                updated = dict(stored)
                updated[prefix] = next_num
                _write_counters(counter_path, updated)
                return f"{prefix}{next_num:04d}"
            finally:
                fcntl.flock(lf.fileno(), fcntl.LOCK_UN)


def propose_assertion(
    data: dict[str, Any],
    *,
    repo_root: Path,
    agent: str = "statistician",
    date_str: str | None = None,
    note: str = "Initial Assertion proposal",
    validate: bool = True,
) -> Path:
    """Assign a software pending_<8hex> ID, record 'proposed' history, validate, and write."""
    assertions_dir = repo_root / "assertions"
    pending_dir = assertions_dir / "pending"
    pending_dir.mkdir(parents=True, exist_ok=True)
    aid = f"pending_{uuid.uuid4().hex[:8]}"
    record = dict(data)
    record["schema_version"] = record.get("schema_version") or "1.0.0"
    record["assertion_id"] = aid
    record["status"] = "pending"
    history = list(record.get("curation_history") or [])
    history.append({"event": "proposed", "agent": agent, "date": date_str or _today_utc(), "note": note})
    record["curation_history"] = history

    out_path = pending_dir / f"{aid}.json"
    if validate:
        av = _load_validator(repo_root)
        schema = av.load_schema(assertions_dir / "schema.json")
        contract = av.load_contract(
            repo_root / "scientific-governance" / "scientific-claim-rules" / "assertion_contract.yaml"
        )
        res = av.validate_assertion_dict(
            record,
            file_path=out_path,
            schema=schema,
            contract=contract,
            claims_dir=repo_root / "claims" / "accepted",
            repo_root=repo_root,
        )
        if not res.ok:
            raise ValueError("Assertion failed validation:\n" + "\n".join(f"  - {e}" for e in res.errors))

    out_path.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return out_path


def return_assertion(
    pending_id: str,
    *,
    reason: str,
    repo_root: Path,
    agent: str = "assertion-curator",
    date_str: str | None = None,
) -> Path:
    """Record a return event on a pending Assertion without removing it."""
    path = repo_root / "assertions" / "pending" / f"{pending_id}.json"
    if not path.is_file():
        raise FileNotFoundError(f"Pending assertion not found: {path}")
    record = json.loads(path.read_text(encoding="utf-8"))
    record.setdefault("curation_history", []).append(
        {"event": "returned", "agent": agent, "date": date_str or _today_utc(), "note": reason}
    )
    path.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def accept_assertion(
    pending_id: str,
    *,
    repo_root: Path,
    agent: str = "assertion-curator",
    note: str = "Accepted after independent curation",
    date_str: str | None = None,
    supersedes: str | None = None,
) -> Path:
    """Validate, atomically assign A####, move pending -> accepted/<verdict>/, and optionally supersede."""
    assertions_dir = repo_root / "assertions"
    src_path = assertions_dir / "pending" / f"{pending_id}.json"
    if not src_path.is_file():
        raise FileNotFoundError(f"Pending assertion not found: {src_path}")

    accepted_dir = assertions_dir / "accepted"
    accepted_dir.mkdir(parents=True, exist_ok=True)
    counter_path, lock_path = _resolve_counter_paths(assertions_dir, repo_root)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    date_val = date_str or _today_utc()

    av = _load_validator(repo_root)
    schema = av.load_schema(assertions_dir / "schema.json")
    contract = av.load_contract(
        repo_root / "scientific-governance" / "scientific-claim-rules" / "assertion_contract.yaml"
    )

    src_lock = src_path.with_suffix(".lock")
    os.rename(src_path, src_lock)

    try:
        with _THREAD_LOCK:
            with open(lock_path, "a+", encoding="utf-8") as lf:
                fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
                try:
                    stored = _read_counters(counter_path)
                    scan_max = _scan_max_id("A", accepted_dir, repo_root=repo_root)
                    next_num = max(stored["A"], scan_max) + 1
                    new_id = f"A{next_num:04d}"

                    record = json.loads(src_lock.read_text(encoding="utf-8"))
                    record["assertion_id"] = new_id
                    record["status"] = "accepted"
                    if supersedes:
                        record["supersedes"] = supersedes
                    record.setdefault("curation_history", []).append(
                        {"event": "accepted", "agent": agent, "date": date_val, "note": note}
                    )
                    verdict = record.get("verdict")
                    if isinstance(verdict, str) and verdict:
                        dest_dir = accepted_dir / verdict
                        dest_dir.mkdir(parents=True, exist_ok=True)
                        dest_path = dest_dir / f"{new_id}.json"
                    else:
                        dest_path = accepted_dir / f"{new_id}.json"

                    res = av.validate_assertion_dict(
                        record,
                        file_path=dest_path,
                        schema=schema,
                        contract=contract,
                        claims_dir=repo_root / "claims" / "accepted",
                        repo_root=repo_root,
                    )
                    if not res.ok:
                        raise ValueError(
                            "Accepted assertion failed validation:\n" + "\n".join(f"  - {e}" for e in res.errors)
                        )

                    old_path: Path | None = None
                    old_rec: dict[str, Any] | None = None
                    if supersedes:
                        matches = sorted(accepted_dir.rglob(f"{supersedes}.json"))
                        if not matches:
                            raise FileNotFoundError(
                                f"Superseded assertion not found under {accepted_dir}: {supersedes}.json"
                            )
                        old_path = matches[0]
                        old_rec = json.loads(old_path.read_text(encoding="utf-8"))
                        old_rec["status"] = "superseded"
                        old_rec["superseded_by"] = new_id
                        old_rec.setdefault("curation_history", []).append(
                            {
                                "event": "superseded",
                                "agent": agent,
                                "date": date_val,
                                "note": f"Superseded by {new_id}",
                            }
                        )

                    updated = dict(stored)
                    updated["A"] = next_num
                    _write_counters(counter_path, updated)

                    if old_path is not None and old_rec is not None:
                        old_path.write_text(json.dumps(old_rec, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

                    dest_path.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                    src_lock.unlink()
                    return dest_path
                finally:
                    fcntl.flock(lf.fileno(), fcntl.LOCK_UN)
    except Exception:
        if src_lock.exists() and not src_path.exists():
            os.rename(src_lock, src_path)
        raise


def reject_assertion(
    pending_id: str,
    *,
    reason: str,
    repo_root: Path,
    agent: str = "assertion-curator",
    date_str: str | None = None,
) -> Path:
    """Atomically assign AR#### and move pending -> rejected with rejection rationale."""
    assertions_dir = repo_root / "assertions"
    src_path = assertions_dir / "pending" / f"{pending_id}.json"
    if not src_path.is_file():
        raise FileNotFoundError(f"Pending assertion not found: {src_path}")

    rejected_dir = assertions_dir / "rejected"
    rejected_dir.mkdir(parents=True, exist_ok=True)
    counter_path, lock_path = _resolve_counter_paths(assertions_dir, repo_root)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    date_val = date_str or _today_utc()

    src_lock = src_path.with_suffix(".lock")
    os.rename(src_path, src_lock)

    try:
        with _THREAD_LOCK:
            with open(lock_path, "a+", encoding="utf-8") as lf:
                fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
                try:
                    stored = _read_counters(counter_path)
                    scan_max = _scan_max_id("AR", rejected_dir, repo_root=repo_root)
                    next_num = max(stored["AR"], scan_max) + 1
                    new_id = f"AR{next_num:04d}"

                    record = json.loads(src_lock.read_text(encoding="utf-8"))
                    record["assertion_id"] = new_id
                    record["status"] = "rejected"
                    record.setdefault("curation_history", []).append(
                        {"event": "rejected", "agent": agent, "date": date_val, "note": reason}
                    )
                    updated = dict(stored)
                    updated["AR"] = next_num
                    _write_counters(counter_path, updated)

                    dest_path = rejected_dir / f"{new_id}.json"
                    dest_path.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                    src_lock.unlink()
                    return dest_path
                finally:
                    fcntl.flock(lf.fileno(), fcntl.LOCK_UN)
    except Exception:
        if src_lock.exists() and not src_path.exists():
            os.rename(src_lock, src_path)
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="khepri assertion-ids", description="Assertion ID & lifecycle helper.")
    parser.add_argument("--repo-root", type=Path, default=None)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_acc = sub.add_parser("accept", help="Accept a pending Assertion -> A####")
    p_acc.add_argument("pending_id")
    p_acc.add_argument("--agent", default=None)
    p_acc.add_argument("--note", default="Accepted after independent curation")
    p_acc.add_argument("--supersedes", default=None)

    p_rej = sub.add_parser("reject", help="Reject a pending Assertion -> AR####")
    p_rej.add_argument("pending_id")
    p_rej.add_argument("--reason", required=True)
    p_rej.add_argument("--agent", default=None)

    p_ret = sub.add_parser("return", help="Return a pending Assertion for revision")
    p_ret.add_argument("pending_id")
    p_ret.add_argument("--reason", required=True)
    p_ret.add_argument("--agent", default=None)

    ns = parser.parse_args(argv)
    root = ns.repo_root.resolve() if ns.repo_root else find_repo_root()
    default_agent = "assertion-curator"
    try:
        default_agent = load_config(root).agent("assertion_curator").name
    except Exception:
        pass
    agent = ns.agent or default_agent

    if ns.cmd == "accept":
        dest = accept_assertion(ns.pending_id, repo_root=root, agent=agent, note=ns.note, supersedes=ns.supersedes)
        print(f"Accepted -> {dest}")
    elif ns.cmd == "reject":
        dest = reject_assertion(ns.pending_id, reason=ns.reason, repo_root=root, agent=agent)
        print(f"Rejected -> {dest}")
    elif ns.cmd == "return":
        dest = return_assertion(ns.pending_id, reason=ns.reason, repo_root=root, agent=agent)
        print(f"Returned -> {dest}")
    return 0
