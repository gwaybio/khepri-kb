"""Atomic claim ID lifecycle management (pending_<8hex> -> C#### / R####)."""
from __future__ import annotations

import json
import os
import secrets
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from neo4j import Session

_PENDING_PREFIX = "pending_"


def generate_pending_id() -> str:
    """Return an 8-char lowercase hex string for a new pending claim."""
    return secrets.token_hex(4)


def secondary_filename(pending_id: str, repo_root: Path) -> Path:
    """Path of a review-sourced secondary claim in claims/secondary/."""
    return pending_filename(pending_id, repo_root).parent.parent / "secondary" / pending_filename(pending_id, repo_root).name


def _find_pending(pending_id: str, repo_root: Path) -> Path:
    """Locate a not-yet-curated claim in claims/pending/ or claims/secondary/."""
    src = pending_filename(pending_id, repo_root)
    if src.exists():
        return src
    sec = secondary_filename(pending_id, repo_root)
    if sec.exists():
        return sec
    raise FileNotFoundError(f"Pending claim not found: {src} (or {sec})")


def pending_filename(pending_id: str, repo_root: Path) -> Path:
    pid = pending_id[len(_PENDING_PREFIX) :] if pending_id.startswith(_PENDING_PREFIX) else pending_id
    return repo_root / "claims" / "pending" / f"{_PENDING_PREFIX}{pid}.json"


def format_claim_id(prefix: str, value: int) -> str:
    """Format a positive integer counter value as '<prefix><4+ zero-padded digits>'."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"Counter value must be a positive integer, got {value!r}")
    return f"{prefix}{value:04d}"


def _next_neo4j_counter(session: Session, counter_name: str, prefix: str) -> str:
    """Atomically increment a Neo4j counter under an APOC node lock and return the formatted ID."""
    result = session.run(
        """
        MATCH (c:Counter {name: $name})
        CALL apoc.lock.nodes([c])
        SET c.value = c.value + 1
        RETURN c.value AS value
        """,
        name=counter_name,
    )
    record = result.single()
    if record is None:
        raise RuntimeError(
            f"Counter '{counter_name}' not found in Neo4j. Run `khepri build-graph --apply` once to create the counters."
        )
    return format_claim_id(prefix, record["value"])


def accept_claim(
    pending_id: str,
    session: Session,
    curated_by: str,
    curation_date: str,
    repo_root: Path,
) -> str:
    """Atomically assign C#### via Neo4j counter, append accepted event, and move to claims/accepted/."""
    src = _find_pending(pending_id, repo_root)

    lock = src.with_suffix(".lock")
    os.rename(src, lock)
    try:
        claim = json.loads(lock.read_text(encoding="utf-8"))
        if claim.get("source_tier") == "secondary":
            raise ValueError(
                f"Cannot accept pending claim {pending_id}: source_tier is 'secondary' "
                "(extract from the primary paper instead)"
            )
        cid = _next_neo4j_counter(session, "claim_id", "C")
        claim["claim_id"] = cid
        claim["status"] = "accepted"
        claim["pending_id"] = None
        claim["curation_history"] = list(claim.get("curation_history") or []) + [
            {"event": "accepted", "date": curation_date, "agent": curated_by}
        ]
        if curated_by == "human" and claim.get("agent_type") == "text_mining_agent":
            claim["agent_type"] = "manual_validation_of_automated_agent"

        dest = repo_root / "claims" / "accepted" / f"{cid}.json"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(claim, indent=2) + "\n", encoding="utf-8")
        lock.unlink()
    except Exception:
        os.rename(lock, src)
        raise
    return cid


def reject_claim(
    pending_id: str,
    session: Session,
    rejection_class: str,
    reason: str,
    curated_by: str,
    curation_date: str,
    repo_root: Path,
) -> str:
    """Atomically assign R#### via Neo4j counter, append rejected event, and move to claims/rejected/."""
    if rejection_class not in ("structural", "biological"):
        raise ValueError(f"rejection_class must be 'structural' or 'biological', got {rejection_class!r}")
    src = _find_pending(pending_id, repo_root)

    lock = src.with_suffix(".lock")
    os.rename(src, lock)
    try:
        claim = json.loads(lock.read_text(encoding="utf-8"))
        rid = _next_neo4j_counter(session, "rejection_id", "R")
        claim["claim_id"] = rid
        claim["status"] = "rejected"
        claim["pending_id"] = None
        claim["curation_history"] = list(claim.get("curation_history") or []) + [
            {
                "event": "rejected",
                "date": curation_date,
                "agent": curated_by,
                "rejection_class": rejection_class,
                "reason": reason,
            }
        ]
        dest = repo_root / "claims" / "rejected" / f"{rid}.json"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(claim, indent=2) + "\n", encoding="utf-8")
        lock.unlink()
    except Exception:
        os.rename(lock, src)
        raise
    return rid


def _reserve_counter_via_env(counter_name: str, prefix: str, *, user: str = "neo4j") -> str:
    """Connect to Neo4j via NEO4J_URI and NEO4J_PASSWORD and reserve the next atomic ID."""
    from neo4j import GraphDatabase

    uri = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
    pw = os.environ.get("NEO4J_PASSWORD")
    if not pw:
        raise RuntimeError("NEO4J_PASSWORD is not set in the environment (no default).")
    driver = GraphDatabase.driver(uri, auth=(user, pw))
    try:
        with driver.session() as session:
            return _next_neo4j_counter(session, counter_name, prefix)
    finally:
        driver.close()


def reserve_claim_id(repo_root: Path | None = None) -> str:  # noqa: ARG001
    """Atomically reserve the next C#### accepted claim ID from Neo4j."""
    return _reserve_counter_via_env("claim_id", "C")


def reserve_rejection_id(repo_root: Path | None = None) -> str:  # noqa: ARG001
    """Atomically reserve the next R#### rejected claim ID from Neo4j."""
    return _reserve_counter_via_env("rejection_id", "R")
