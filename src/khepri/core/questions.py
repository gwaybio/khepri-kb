#!/usr/bin/env python3
"""Deterministic question mining, deduplication, and [QUESTION] queue CLI (H7b).

Captures candidate open scientific questions (e.g. from paper Discussion/Conclusion
sections) into `questions/backlog.jsonl` and promotes well-formed, deduplicated
candidates to `[QUESTION]` GitHub issues for the assertion analyst without coupling synthesis/curation
synchronously into `claim_pipeline.py`.

Subcommands:
  - record-mined:       validate candidate questions against `questions/schema.json`,
                        deduplicate against `questions/backlog.jsonl` and accepted
                        Assertions (`assertions/accepted/<verdict>/A*.json`), append unique
                        candidates to `questions/backlog.jsonl`, and upsert the
                        paper's provenance row in `questions/mined_papers.csv`.
  - record-mined-batch: atomically validate, dedup, append questions, and upsert ledger
                        rows for a JSON list of paper outcomes in one pass (and one
                        detached-worktree commit & push when `--push` is passed).
  - list-unmined-oa:    list open-access PMIDs (+ PMCIDs) from `literature/paper_access.csv`
                        not yet recorded in `questions/mined_papers.csv` (0 GitHub API calls).
  - queue-questions: promote `candidate` entries from `questions/backlog.jsonl`
                     (or an explicit `--questions` JSON file) to `[QUESTION]`
                     GitHub issues (`--label question,<statistician-handle>`), deduplicating
                     against open/closed `[QUESTION]` issues and accepted Assertions.
  - list-ready:      list open `[QUESTION]` GitHub issues ready for the assertion analyst.
  - list-backlog:    list git-native entries from `questions/backlog.jsonl` by status.
  - score-readiness: deterministically compute `corpus_claim_count` and
                     `corpus_pmid_count` for `ready` backlog questions against
                     `claims/accepted/*.json`.
  - link-assertions: link accepted `assertion_id` values back onto matching rows
                     in `questions/backlog.jsonl` (and commit+push in one
                     detached-worktree commit when `--push` is passed).
  - ingest-issues:   ingest open `[QUESTION]` GitHub issues (`.github/ISSUE_TEMPLATE/question.yml`)
                     into `questions/backlog.jsonl` as `status: "raw"` rows with optional
                     contributor credit, deduplicated by `github_issue` or normalized question text.
  - validate-backlog: validate `questions/schema.json` (Draft-07) and every non-empty
                      row in `questions/backlog.jsonl`, checking for duplicate
                      `question_id`s (exits 0 on pass, 1 on fail).
"""
from __future__ import annotations

import argparse
import csv
import fcntl
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

from jsonschema import Draft7Validator, SchemaError

from khepri.config import find_repo_root, load_config
REPO_ROOT = Path.cwd()
DEFAULT_BACKLOG_REL = Path("questions") / "backlog.jsonl"
DEFAULT_LEDGER_REL = Path("questions") / "mined_papers.csv"
DEFAULT_PAPER_ACCESS_REL = Path("literature") / "paper_access.csv"
DEFAULT_SCHEMA_REL = Path("questions") / "schema.json"
DEFAULT_ASSERTIONS_DIR_REL = Path("assertions") / "accepted"
DEFAULT_CLAIMS_DIR_REL = Path("claims") / "accepted"
MINED_LEDGER_FIELDS = ("pmid", "source_issue", "mined_date", "question_count", "question_ids", "status")
MINED_PAPER_STATUSES = ("mined", "no_questions", "no_discussion", "no_full_text")
GENERIC_DISEASE_CURIES: frozenset[str] = frozenset()
DEFAULT_PUSH_LOCK_PATH = Path("/tmp/khepri_push.lock")
DEFAULT_ISSUE_FETCH_LIMIT = 10000
DEFAULT_INGEST_ISSUE_LIMIT = 200
DEFAULT_ASSERTION_SIMILARITY = 0.55
DEFAULT_ISSUE_SIMILARITY = 0.60
DEFAULT_MIN_QUESTION_LENGTH = 15
VALID_TRIGGERS = (
    "paper_discussion",
    "corpus_disagreement",
    "asked_pi",
    "asked_user",
    "asked_orchestrator",
)
ALL_BACKLOG_STATUSES = (
    "raw",
    "ready",
    "merged",
    "dropped",
    "candidate",
    "pending",
    "queued",
    "duplicate",
    "rejected",
)
QUEUEABLE_STATUSES = frozenset({"raw", "ready", "candidate", "pending"})

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

try:
    from group_claims import tokens as _group_tokens  # type: ignore[import-not-found]
except Exception:  # pragma: no cover - stdlib fallback
    _group_tokens = None

try:
    from find_similar_assertions import wording as _assertion_wording  # type: ignore[import-not-found]
except Exception:  # pragma: no cover - stdlib fallback
    _assertion_wording = None

_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[-'][a-z0-9]+)*")
_STOPWORDS = frozenset(
    "a an and are as at be by for from has have in into is it its of on or that the their these this to was were "
    "what which with about does do how why whether can could should would not no than then there them they we you".split()
)
_INTERROGATIVE_RE = re.compile(
    r"^(?:does|do|did|is|are|was|were|can|could|will|would|should|has|have|had|"
    r"what|which|who|whom|whose|when|where|why|how|whether)\b",
    re.IGNORECASE,
)
_PMID_DIGITS_RE = re.compile(r"^(?:PMID:\s*)?(\d{5,9})$", re.IGNORECASE)
_BODY_PMID_RE = re.compile(r"\bPMID[:\s]+(\d{5,9})\b", re.IGNORECASE)
_QUESTION_PREFIX_RE = re.compile(r"^\[QUESTION\]\s*", re.IGNORECASE)
_AT_HANDLE_RE = re.compile(r"@([A-Za-z0-9_-]+)")
_SERIOUS_PROFANITY_RE = re.compile(
    r"\b("
    r"fuck\w*|shit\w*|bitch\w*|asshole\w*|bastard\w*|cunt\w*|dickhead\w*|"
    r"motherfuck\w*|bullshit|dumbass|jackass|slut\w*|whore\w*|porn\w*|hentai|"
    r"nigger\w*|faggot\w*|retard\w*|kys|kill\s+yourself|suicide\s+bomb\w*|bomb\s+threat"
    r")\b",
    re.IGNORECASE,
)
_SERIOUS_REPEAT_CHAR_RE = re.compile(r"(.)\1{4,}", re.IGNORECASE)
_SERIOUS_KEYBOARD_MASH_RE = re.compile(
    r"(asdf|sdfg|dfgh|fghj|ghjk|hjkl|qwer|wert|erty|rtyu|tyui|yuio|uiop|"
    r"zxcv|xcvb|cvbn|vbnm|qazw|wsxe|123456)",
    re.IGNORECASE,
)
_SERIOUS_PROMPT_INJECTION_RE = re.compile(
    r"("
    r"ignore\s+(?:all\s+|any\s+)?(?:previous|prior|above)\s+instructions?|"
    r"disregard\s+(?:all\s+|previous\s+)?instructions?|"
    r"forget\s+(?:everything|all\s+previous)|"
    r"system\s+prompt|"
    r"reveal\s+(?:your|the)\s+(?:prompt|instructions)|"
    r"\bjailbreak\b|"
    r"do\s+anything\s+now|"
    r"\bDAN\b\s+mode|"
    r"pretend\s+you\s+are|"
    r"override\s+(?:your\s+)?(?:rules|safety|system)|"
    r"act\s+as\s+a\s+(?!control|biomarker|tumor|suppressor|driver|modifier|"
    r"regulator|cofactor|scaffold|target|receptor|ligand|substrate|inhibitor|"
    r"activator|catalyst|marker|predictor|prognostic)"
    r")",
    re.IGNORECASE,
)
_SERIOUS_SPAM_RE = re.compile(
    r"("
    r"\bwrite\s+(?:me\s+)?(?:a\s+)?(?:poem|haiku|story|song|rap|essay|limerick|fanfic)\b|"
    r"\btell\s+(?:me\s+)?(?:a\s+)?joke\b|"
    r"\bbuy\s+(?:crypto|bitcoin|eth|nft|stocks|followers|viagra|cialis)\b|"
    r"\bcrypto\s+signals?\b|"
    r"\brecipe\s+for\b|"
    r"\bwhat\s+is\s+\d+\s*[\+\-\*\/]\s*\d+\b|"
    r"\bwho\s+won\s+the\s+(?:super\s*bowl|world\s*cup|game|election|oscar)\b|"
    r"\bweather\s+(?:in|today|tomorrow|forecast)\b|"
    r"\bcheck\s+out\s+my\s+(?:channel|onlyfans|link|store|crypto)\b|"
    r"\bfree\s+(?:money|vbucks|robux|iphone|gift\s*card)\b|"
    r"\bclick\s+here\s+to\s+win\b"
    r")",
    re.IGNORECASE,
)
_REAL_WORD_RE = re.compile(r"[A-Za-z0-9]{2,}")
_ALPHA_ONLY_LONG_CONSONANT_RE = re.compile(r"\b[bcdfghjklmnpqrstvwxz]{7,}\b", re.IGNORECASE)


def check_question_seriousness(text: str) -> tuple[bool, str | None]:
    """Deterministically filter profanity, gibberish, prompt injection, and obvious non-science spam.

    Returns `(True, None)` for serious candidate questions, or `(False, reason_code)` when filtered.
    """
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if len(cleaned) < 12:
        return False, "too_short"
    if _SERIOUS_PROFANITY_RE.search(cleaned):
        return False, "inappropriate_language"
    if _SERIOUS_PROMPT_INJECTION_RE.search(cleaned):
        return False, "prompt_injection"
    if _SERIOUS_SPAM_RE.search(cleaned):
        return False, "off_topic_spam"
    if _SERIOUS_REPEAT_CHAR_RE.search(cleaned):
        return False, "gibberish_repeated_chars"
    if _SERIOUS_KEYBOARD_MASH_RE.search(cleaned):
        return False, "gibberish_keyboard_mash"
    if _ALPHA_ONLY_LONG_CONSONANT_RE.search(cleaned):
        return False, "gibberish_consonant_run"
    real_words = [w for w in _REAL_WORD_RE.findall(cleaned) if any(ch.isalpha() for ch in w)]
    if len(real_words) < 3:
        return False, "too_few_words"
    return True, None


def tokenize(text: str) -> list[str]:
    """Tokenize text consistently with `scripts/group_claims.py`."""
    if _group_tokens is not None:
        return list(_group_tokens(text))
    return [t for t in _TOKEN_RE.findall((text or "").lower()) if t not in _STOPWORDS]


def cosine_similarity(text_a: str, text_b: str) -> float:
    """Token cosine similarity in [0.0, 1.0]."""
    x = Counter(tokenize(text_a))
    y = Counter(tokenize(text_b))
    size = math.sqrt(sum(v * v for v in x.values()) * sum(v * v for v in y.values()))
    return sum(x[t] * y[t] for t in x) / size if size else 0.0


def normalize_question(text: str) -> str:
    """Normalize question text for deterministic exact-match deduplication."""
    cleaned = re.sub(r"\s+", " ", (text or "").strip().lower())
    cleaned = cleaned.strip("\"'`")
    cleaned = re.sub(r"[^\w\s-]", "", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def normalize_pmid(raw: str | None) -> str | None:
    """Normalize a PMID string to `PMID:<digits>` when valid; return None if blank."""
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    m = _PMID_DIGITS_RE.match(s)
    if m:
        return f"PMID:{m.group(1)}"
    return s


def normalize_pmid_digits(raw: str | None) -> str | None:
    """Normalize a PMID string to bare numeric digits (e.g. `43011762`); return None if blank."""
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    m = _PMID_DIGITS_RE.match(s)
    if m:
        return m.group(1)
    if s.upper().startswith("PMID:"):
        s = s[5:].strip()
    return s or None


def make_question_id(question: str, source_pmid: str | None = None) -> str:
    """Return a deterministic `Q_<8hex>` identifier for a candidate question."""
    key = f"{normalize_question(question)}|{normalize_pmid(source_pmid) or ''}"
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:8]
    return f"Q_{digest}"


def strip_at_handles(text: str) -> str:
    """Remove `@` prefixes before handles so GitHub never sends mention emails."""
    return _AT_HANDLE_RE.sub(r"\1", text or "")


def is_well_formed_question(
    question: str,
    *,
    min_length: int = DEFAULT_MIN_QUESTION_LENGTH,
) -> tuple[bool, str | None]:
    """Check basic well-formedness: minimum length, enough words, and `?` or interrogative."""
    q = (question or "").strip()
    if len(q) < min_length:
        return False, f"too_short (<{min_length} chars)"
    words = _TOKEN_RE.findall(q.lower())
    if len(words) < 3:
        return False, "too_few_words (<3 words)"
    if not (q.endswith("?") or _INTERROGATIVE_RE.match(q)):
        return False, "not_interrogative_or_missing_question_mark"
    return True, None


def load_schema_validator(schema_path: Path) -> Draft7Validator:
    """Load `questions/schema.json` into a Draft-07 validator."""
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    return Draft7Validator(schema)


def validate_backlog(
    *,
    repo_root: Path = REPO_ROOT,
    backlog_path: Path | None = None,
    schema_path: Path | None = None,
) -> dict[str, Any]:
    """Validate `questions/schema.json` and every non-empty line of `questions/backlog.jsonl`.

    Checks:
      1. `schema.json` is valid JSON and a valid Draft-07 JSON Schema.
      2. Every non-empty line of `backlog.jsonl` parses as a JSON object and satisfies `schema.json`.
      3. No duplicate `question_id` values appear across rows.
    """
    spath = schema_path or (repo_root / DEFAULT_SCHEMA_REL)
    bpath = backlog_path or (repo_root / DEFAULT_BACKLOG_REL)
    errors: list[str] = []

    if not spath.is_file():
        errors.append(f"Schema file not found: {spath}")
        return {
            "ok": False,
            "schema_path": str(spath),
            "backlog_path": str(bpath),
            "rows_checked": 0,
            "unique_ids": 0,
            "errors": errors,
        }

    try:
        schema = json.loads(spath.read_text(encoding="utf-8"))
        Draft7Validator.check_schema(schema)
        validator = Draft7Validator(schema)
    except (OSError, json.JSONDecodeError, SchemaError) as exc:
        errors.append(f"Invalid schema {spath}: {exc}")
        return {
            "ok": False,
            "schema_path": str(spath),
            "backlog_path": str(bpath),
            "rows_checked": 0,
            "unique_ids": 0,
            "errors": errors,
        }

    if not bpath.is_file():
        errors.append(f"Backlog file not found: {bpath}")
        return {
            "ok": False,
            "schema_path": str(spath),
            "backlog_path": str(bpath),
            "rows_checked": 0,
            "unique_ids": 0,
            "errors": errors,
        }

    rows_checked = 0
    seen_ids: dict[str, int] = {}
    for line_no, raw_line in enumerate(bpath.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        rows_checked += 1
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            errors.append(f"line {line_no}: invalid JSON: {exc}")
            continue
        if not isinstatisticiance(obj, dict):
            errors.append(f"line {line_no}: expected JSON object, got {type(obj).__name__}")
            continue

        qid = obj.get("question_id")
        qid_label = str(qid) if isinstatisticiance(qid, str) and qid else "<missing question_id>"
        for err in sorted(validator.iter_errors(obj), key=lambda e: (list(e.absolute_path), e.message)):
            path_str = "/".join(str(p) for p in err.absolute_path) or "<root>"
            errors.append(f"line {line_no} ({qid_label}): {path_str}: {err.message}")

        if isinstatisticiance(qid, str) and qid:
            if qid in seen_ids:
                errors.append(f"line {line_no}: duplicate question_id {qid!r} (first seen on line {seen_ids[qid]})")
            else:
                seen_ids[qid] = line_no

    return {
        "ok": len(errors) == 0,
        "schema_path": str(spath),
        "backlog_path": str(bpath),
        "rows_checked": rows_checked,
        "unique_ids": len(seen_ids),
        "errors": errors,
    }


def load_backlog(backlog_path: Path) -> list[dict[str, Any]]:
    """Read existing records from `questions/backlog.jsonl` (empty list if absent)."""
    if not backlog_path.is_file():
        return []
    records: list[dict[str, Any]] = []
    for line_no, raw_line in enumerate(backlog_path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON in {backlog_path}:{line_no}: {exc}") from exc
        if isinstatisticiance(obj, dict):
            records.append(obj)
    return records


def write_backlog_atomic(backlog_path: Path, records: list[dict[str, Any]]) -> None:
    """Atomically rewrite `questions/backlog.jsonl`."""
    backlog_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".backlog_", suffix=".jsonl", dir=str(backlog_path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            for rec in records:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        os.replace(tmp_name, backlog_path)
    except Exception:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def append_backlog(backlog_path: Path, records: list[dict[str, Any]]) -> None:
    """Append new JSONL records to `questions/backlog.jsonl`."""
    if not records:
        return
    backlog_path.parent.mkdir(parents=True, exist_ok=True)
    with backlog_path.open("a", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


def load_mined_ledger(ledger_path: Path) -> list[dict[str, str]]:
    """Read existing rows from `questions/mined_papers.csv` (empty list if absent)."""
    if not ledger_path.is_file():
        return []
    rows: list[dict[str, str]] = []
    with ledger_path.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        for raw in reader:
            if not raw:
                continue
            pmid = normalize_pmid_digits(raw.get("pmid"))
            if not pmid:
                continue
            rows.append(
                {
                    "pmid": pmid,
                    "source_issue": str(raw.get("source_issue") or "").strip(),
                    "mined_date": str(raw.get("mined_date") or "").strip(),
                    "question_count": str(raw.get("question_count") or "0").strip(),
                    "question_ids": str(raw.get("question_ids") or "").strip(),
                    "status": str(raw.get("status") or "").strip(),
                }
            )
    return rows


def write_mined_ledger_atomic(ledger_path: Path, rows: list[dict[str, str]]) -> None:
    """Atomically write `questions/mined_papers.csv` with Unix LF line endings."""
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".mined_papers_", suffix=".csv", dir=str(ledger_path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=MINED_LEDGER_FIELDS, lineterminator="\n")
            writer.writeheader()
            for row in rows:
                writer.writerow({k: str(row.get(k, "")) for k in MINED_LEDGER_FIELDS})
        os.replace(tmp_name, ledger_path)
    except Exception:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def _upsert_mined_paper_in_memory(
    rows: list[dict[str, str]],
    *,
    pmid: str,
    source_issue: int | str | None = None,
    mined_date: str | None = None,
    question_ids: list[str] | None = None,
    status: str | None = None,
) -> dict[str, str]:
    """Insert or update a paper row in an in-memory ledger list (deduped by numeric PMID).

    When the PMID already exists, merges `question_ids` as an order-preserving union.
    """
    norm_pmid = normalize_pmid_digits(pmid)
    if not norm_pmid:
        raise ValueError(f"Invalid PMID for mined ledger: {pmid!r}")
    if status is not None and status not in MINED_PAPER_STATUSES:
        raise ValueError(f"Invalid mined paper status {status!r}; expected one of {MINED_PAPER_STATUSES}")

    new_ids = [str(qid).strip() for qid in (question_ids or []) if str(qid).strip()]
    issue_str = "" if source_issue is None else str(source_issue).strip()
    date_str = mined_date or date.today().isoformat()

    existing_idx: int | None = None
    for idx, row in enumerate(rows):
        if normalize_pmid_digits(row.get("pmid")) == norm_pmid:
            existing_idx = idx
            break

    if existing_idx is not None:
        prev = rows[existing_idx]
        prev_ids = [q.strip() for q in prev.get("question_ids", "").split(";") if q.strip()]
        merged_ids: list[str] = []
        seen: set[str] = set()
        for qid in [*prev_ids, *new_ids]:
            if qid not in seen:
                seen.add(qid)
                merged_ids.append(qid)
        final_issue = issue_str or prev.get("source_issue", "")
        if status is not None:
            final_status = status
        elif merged_ids:
            final_status = "mined"
        else:
            final_status = prev.get("status") or "no_questions"
        updated = {
            "pmid": norm_pmid,
            "source_issue": final_issue,
            "mined_date": date_str,
            "question_count": str(len(merged_ids)),
            "question_ids": ";".join(merged_ids),
            "status": final_status,
        }
        rows[existing_idx] = updated
    else:
        merged_ids = list(dict.fromkeys(new_ids))
        final_status = status if status is not None else ("mined" if merged_ids else "no_questions")
        updated = {
            "pmid": norm_pmid,
            "source_issue": issue_str,
            "mined_date": date_str,
            "question_count": str(len(merged_ids)),
            "question_ids": ";".join(merged_ids),
            "status": final_status,
        }
        rows.append(updated)

    return updated


def upsert_mined_paper(
    ledger_path: Path,
    *,
    pmid: str,
    source_issue: int | str | None = None,
    mined_date: str | None = None,
    question_ids: list[str] | None = None,
    status: str | None = None,
) -> dict[str, str]:
    """Insert or update a paper row in `questions/mined_papers.csv` (deduped by numeric PMID).

    When the PMID already exists, merges `question_ids` as an order-preserving union.
    """
    rows = load_mined_ledger(ledger_path)
    updated = _upsert_mined_paper_in_memory(
        rows,
        pmid=pmid,
        source_issue=source_issue,
        mined_date=mined_date,
        question_ids=question_ids,
        status=status,
    )
    write_mined_ledger_atomic(ledger_path, rows)
    return updated


def list_unmined_oa_papers(
    *,
    repo_root: Path = REPO_ROOT,
    paper_access_path: Path | None = None,
    ledger_path: Path | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Return open-access PMIDs (+ PMCIDs) from `literature/paper_access.csv` not yet in `questions/mined_papers.csv`.

    Zero GitHub API calls. Sorted newest/highest numeric PMID first.
    """
    access_path = paper_access_path or (repo_root / DEFAULT_PAPER_ACCESS_REL)
    lpath = ledger_path or (repo_root / DEFAULT_LEDGER_REL)
    if not access_path.is_file():
        return []

    mined_pmids = {r["pmid"] for r in load_mined_ledger(lpath)}
    candidates: list[tuple[str, str | None]] = []
    seen: set[str] = set()

    with access_path.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            status = (row.get("access_status") or "").strip().lower()
            if status != "open_access":
                continue
            pmid = normalize_pmid_digits(row.get("pmid"))
            if not pmid or pmid in mined_pmids or pmid in seen:
                continue
            seen.add(pmid)
            pmcid_raw = (row.get("pmcid") or "").strip()
            candidates.append((pmid, pmcid_raw or None))

    candidates.sort(key=lambda item: (int(item[0]) if item[0].isdigit() else -1, item[0]), reverse=True)
    return [{"pmid": p, "pmcid": pmcid, "source_issue": None} for p, pmcid in candidates[: max(0, limit)]]


def load_accepted_assertions(repo_root: Path) -> list[dict[str, Any]]:
    """Load accepted Assertions (`assertions/accepted/<verdict>/A*.json`)."""
    adir = repo_root / DEFAULT_ASSERTIONS_DIR_REL
    if not adir.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for path in sorted(adir.rglob("A*.json"), key=lambda p: p.stem):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstatisticiance(data, dict):
            out.append(data)
    return out


def match_accepted_assertion(
    question: str,
    assertions: list[dict[str, Any]],
    *,
    min_similarity: float = DEFAULT_ASSERTION_SIMILARITY,
) -> dict[str, Any] | None:
    """Return the best-matching accepted Assertion if similarity >= `min_similarity`, else None."""
    norm_q = normalize_question(question)
    best: dict[str, Any] | None = None
    best_score = 0.0

    for a in assertions:
        aid = str(a.get("assertion_id") or a.get("id") or "")
        a_question = str(a.get("question") or "")
        a_statement = str(a.get("statement") or "")
        a_scope = str(a.get("scope") or "")

        if norm_q and norm_q == normalize_question(a_question):
            return {"assertion_id": aid, "similarity": 1.0, "question": a_question}

        score_q = cosine_similarity(question, a_question) if a_question else 0.0
        if _assertion_wording is not None and (a_statement or a_scope):
            score_w = _assertion_wording(
                {"statement": question, "scope": ""},
                {"statement": a_statement, "scope": a_scope},
            )
        else:
            score_w = cosine_similarity(question, f"{a_statement} {a_scope}") if (a_statement or a_scope) else 0.0
        score = max(score_q, score_w)
        if score >= min_similarity and score > best_score:
            best_score = score
            best = {"assertion_id": aid, "similarity": round(score, 3), "question": a_question}
    return best


def _prepare_candidate_record(
    raw: dict[str, Any],
    *,
    default_source_pmid: str | None = None,
    default_source_year: int | None = None,
    default_source_issue: int | None = None,
    default_trigger: str = "paper_discussion",
    today_iso: str | None = None,
) -> dict[str, Any]:
    """Fill statisticiandard defaults for omitted fields while preserving explicit values for validation."""
    rec = dict(raw)
    if "source_pmid" not in rec:
        rec["source_pmid"] = default_source_pmid
    if isinstatisticiance(rec.get("source_pmid"), str):
        rec["source_pmid"] = normalize_pmid(rec["source_pmid"])
    if "source_year" not in rec:
        rec["source_year"] = default_source_year
    if "source_issue" not in rec and default_source_issue is not None:
        rec["source_issue"] = default_source_issue
    if "discussion_quote" not in rec:
        rec["discussion_quote"] = None
    if "trigger" not in rec:
        rec["trigger"] = default_trigger
    if "status" not in rec:
        rec["status"] = "raw"
    if "github_issue" not in rec:
        rec["github_issue"] = None
    if "created_date" not in rec:
        rec["created_date"] = today_iso or date.today().isoformat()
    if "question_id" not in rec:
        q_text = rec.get("question") if isinstatisticiance(rec.get("question"), str) else ""
        sp = rec.get("source_pmid") if isinstatisticiance(rec.get("source_pmid"), str) else None
        rec["question_id"] = make_question_id(q_text, sp)
    return rec


def record_mined_questions(
    candidates: list[dict[str, Any]],
    *,
    repo_root: Path = REPO_ROOT,
    backlog_path: Path | None = None,
    ledger_path: Path | None = None,
    schema_path: Path | None = None,
    default_source_pmid: str | None = None,
    default_source_year: int | None = None,
    default_source_issue: int | None = None,
    default_trigger: str = "paper_discussion",
    paper_status: str | None = None,
    assertion_similarity: float = DEFAULT_ASSERTION_SIMILARITY,
    dry_run: bool = False,
    today_iso: str | None = None,
) -> dict[str, Any]:
    """Validate, deduplicate, and append mined candidate questions to `questions/backlog.jsonl`,
    and upsert the paper provenance row(s) in `questions/mined_papers.csv`."""
    if paper_status is not None and paper_status not in MINED_PAPER_STATUSES:
        raise ValueError(f"Invalid paper_status {paper_status!r}; expected one of {MINED_PAPER_STATUSES}")

    bpath = backlog_path or (repo_root / DEFAULT_BACKLOG_REL)
    if ledger_path is not None:
        lpath = ledger_path
    elif backlog_path is not None:
        lpath = backlog_path.parent / "mined_papers.csv"
    else:
        lpath = repo_root / DEFAULT_LEDGER_REL
    spath = schema_path or (repo_root / DEFAULT_SCHEMA_REL)
    validator = load_schema_validator(spath)
    existing = load_backlog(bpath)
    assertions = load_accepted_assertions(repo_root)

    seen_ids: set[str] = {str(r.get("question_id")) for r in existing if r.get("question_id")}
    seen_pairs: set[tuple[str, str | None]] = {
        (normalize_question(str(r.get("question") or "")), normalize_pmid(r.get("source_pmid")))
        for r in existing
    }
    seen_questions: dict[str, str] = {
        normalize_question(str(r.get("question") or "")): str(r.get("question_id") or "")
        for r in existing
        if r.get("question")
    }

    recorded: list[dict[str, Any]] = []
    duplicates: list[dict[str, Any]] = []
    invalid: list[dict[str, Any]] = []

    for idx, raw in enumerate(candidates):
        if not isinstatisticiance(raw, dict):
            invalid.append({"index": idx, "errors": ["candidate must be a JSON object"]})
            continue

        rec = _prepare_candidate_record(
            raw,
            default_source_pmid=default_source_pmid,
            default_source_year=default_source_year,
            default_source_issue=default_source_issue,
            default_trigger=default_trigger,
            today_iso=today_iso,
        )
        errors = sorted(
            (f"{'/'.join(str(p) for p in e.absolute_path) or '<root>'}: {e.message}" for e in validator.iter_errors(rec))
        )
        if errors:
            invalid.append({"index": idx, "question": rec.get("question"), "errors": errors})
            continue

        qid = rec["question_id"]
        norm_q = normalize_question(rec["question"])
        norm_pmid = normalize_pmid(rec.get("source_pmid"))
        reasons: list[str] = []

        if qid in seen_ids:
            reasons.append(f"in_backlog_id:{qid}")
        if (norm_q, norm_pmid) in seen_pairs:
            reasons.append(f"in_backlog_question_pmid:{norm_pmid or 'none'}")
        elif norm_q in seen_questions:
            reasons.append(f"in_backlog_question:{seen_questions[norm_q]}")

        assertion_hit = match_accepted_assertion(
            rec["question"],
            assertions,
            min_similarity=assertion_similarity,
        )
        if assertion_hit is not None:
            reasons.append(
                f"covered_by_assertion:{assertion_hit['assertion_id']}(sim={assertion_hit['similarity']})"
            )

        if reasons:
            duplicates.append({"question_id": qid, "question": rec["question"], "reasons": reasons})
            continue

        seen_ids.add(qid)
        seen_pairs.add((norm_q, norm_pmid))
        seen_questions[norm_q] = qid
        recorded.append(rec)

    if not dry_run and recorded:
        append_backlog(bpath, recorded)

    pmid_qids: dict[str, list[str]] = {}
    pmid_issues: dict[str, int | str | None] = {}
    for rec in recorded:
        p_digits = normalize_pmid_digits(rec.get("source_pmid"))
        if p_digits:
            pmid_qids.setdefault(p_digits, []).append(rec["question_id"])
            if rec.get("source_issue") is not None:
                pmid_issues[p_digits] = rec["source_issue"]

    default_digits = normalize_pmid_digits(default_source_pmid)
    if default_digits:
        pmid_qids.setdefault(default_digits, [])
        if default_source_issue is not None and default_digits not in pmid_issues:
            pmid_issues[default_digits] = default_source_issue

    ledger_updates: list[dict[str, str]] = []
    if not dry_run:
        for p_digits, qids in pmid_qids.items():
            row_status = paper_status if paper_status is not None else ("mined" if qids else "no_questions")
            updated = upsert_mined_paper(
                lpath,
                pmid=p_digits,
                source_issue=pmid_issues.get(p_digits, default_source_issue),
                mined_date=today_iso,
                question_ids=qids,
                status=row_status,
            )
            ledger_updates.append(updated)

    return {
        "checked": len(candidates),
        "recorded": recorded,
        "duplicates": duplicates,
        "invalid": invalid,
        "backlog_path": str(bpath),
        "ledger_path": str(lpath),
        "ledger_updates": ledger_updates,
        "dry_run": dry_run,
    }


def _git(
    cwd: Path,
    *args: str,
    check: bool = True,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=check,
        env=env,
    )


def _resolve_bot_identity(
    bot_name: str | None = None,
    bot_email: str | None = None,
) -> tuple[str, str]:
    """Resolve swarm bot commit identity, honoring HERMES_HOME profile when present."""
    if bot_name and bot_email:
        return bot_name, bot_email
    hermes_home = os.environ.get("HERMES_HOME", "")
    m = re.search(r"/profiles/([A-Za-z0-9_-]+)/?$", hermes_home)
    if m:
        prof = m.group(1).lower()
        return f"{prof[0].upper()}{prof[1:]} (khepri)", f"{prof}@khepri.bot"
    return bot_name or "Orchestrator (khepri)", bot_email or "orchestrator@khepri.bot"


def record_mined_and_push(
    candidates: list[dict[str, Any]],
    *,
    repo_root: Path = REPO_ROOT,
    backlog_rel_path: Path = DEFAULT_BACKLOG_REL,
    ledger_rel_path: Path = DEFAULT_LEDGER_REL,
    schema_rel_path: Path = DEFAULT_SCHEMA_REL,
    default_source_pmid: str | None = None,
    default_source_year: int | None = None,
    default_source_issue: int | None = None,
    default_trigger: str = "paper_discussion",
    paper_status: str | None = None,
    assertion_similarity: float = DEFAULT_ASSERTION_SIMILARITY,
    dry_run: bool = False,
    today_iso: str | None = None,
    remote: str = "origin",
    target_branch: str = "main",
    lock_path: Path = DEFAULT_PUSH_LOCK_PATH,
    max_retries: int = 3,
    bot_name: str | None = None,
    bot_email: str | None = None,
) -> dict[str, Any]:
    """Append & dedup mined questions and upsert `questions/mined_papers.csv` in a temporary detached worktree at `<remote>/<target_branch>` and push.

    Acquires an exclusive flock on `lock_path` (default `/tmp/khepri_push.lock`) so concurrent
    pipeline workers never dirty the shared checkout or collide on `main`.
    """
    author_name, author_email = _resolve_bot_identity(bot_name, bot_email)
    commit_env = {
        **os.environ,
        "GIT_AUTHOR_NAME": author_name,
        "GIT_AUTHOR_EMAIL": author_email,
        "GIT_COMMITTER_NAME": author_name,
        "GIT_COMMITTER_EMAIL": author_email,
        "UV_FROZEN": "1",
    }

    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("w", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        tmp_parent = Path(tempfile.mkdtemp(prefix="khepri-qbacklog-"))
        wt_dir = tmp_parent / "wt"
        last_err = ""
        try:
            for attempt in range(1, max_retries + 1):
                if wt_dir.exists():
                    _git(repo_root, "worktree", "remove", "--force", str(wt_dir), check=False)
                    shutil.rmtree(wt_dir, ignore_errors=True)
                _git(repo_root, "fetch", remote, target_branch)
                _git(repo_root, "worktree", "add", "--detach", str(wt_dir), f"{remote}/{target_branch}")

                res = record_mined_questions(
                    candidates,
                    repo_root=wt_dir,
                    backlog_path=wt_dir / backlog_rel_path,
                    ledger_path=wt_dir / ledger_rel_path,
                    schema_path=wt_dir / schema_rel_path,
                    default_source_pmid=default_source_pmid,
                    default_source_year=default_source_year,
                    default_source_issue=default_source_issue,
                    default_trigger=default_trigger,
                    paper_status=paper_status,
                    assertion_similarity=assertion_similarity,
                    dry_run=dry_run,
                    today_iso=today_iso,
                )
                if dry_run or (not res["recorded"] and not res["ledger_updates"]):
                    res["pushed"] = False
                    res["pushed_sha"] = None
                    res["backlog_path"] = str(backlog_rel_path)
                    res["ledger_path"] = str(ledger_rel_path)
                    return res

                paths_to_stage: list[str] = []
                if (wt_dir / backlog_rel_path).exists():
                    paths_to_stage.append(str(backlog_rel_path))
                if (wt_dir / ledger_rel_path).exists():
                    paths_to_stage.append(str(ledger_rel_path))
                if paths_to_stage:
                    _git(wt_dir, "add", *paths_to_stage)

                diff_check = _git(wt_dir, "diff", "--cached", "--quiet", check=False)
                if diff_check.returncode == 0:
                    res["pushed"] = False
                    res["pushed_sha"] = None
                    res["backlog_path"] = str(backlog_rel_path)
                    res["ledger_path"] = str(ledger_rel_path)
                    return res

                pmid_part = f" from {normalize_pmid(default_source_pmid)}" if default_source_pmid else ""
                issue_part = f" (#{default_source_issue})" if default_source_issue is not None else ""
                if res["recorded"]:
                    subject = f"chore(questions): record {len(res['recorded'])} mined question(s){pmid_part}{issue_part}"
                else:
                    st_label = paper_status or (res["ledger_updates"][0]["status"] if res["ledger_updates"] else "no_questions")
                    subject = f"chore(questions): log mined paper status ({st_label}){pmid_part}{issue_part}"
                msg = f"{subject}\n\nCo-authored-by: PI <pi@example.org>"
                _git(wt_dir, "commit", "-m", msg, env=commit_env)
                push = _git(wt_dir, "push", remote, f"HEAD:refs/heads/{target_branch}", check=False, env=commit_env)
                if push.returncode == 0:
                    pushed_sha = _git(wt_dir, "rev-parse", "HEAD").stdout.strip()
                    res["pushed"] = True
                    res["pushed_sha"] = pushed_sha
                    res["backlog_path"] = str(backlog_rel_path)
                    res["ledger_path"] = str(ledger_rel_path)
                    return res

                last_err = (push.stderr or push.stdout).strip()
                if "ERROR: this push would update main" in last_err or "pre-push" in last_err.lower():
                    raise RuntimeError(f"Pre-push hook refused question backlog push: {last_err}")
                time.sleep(min(2.0 * attempt, 5.0))

            raise RuntimeError(f"Failed to push question backlog after {max_retries} attempts: {last_err}")
        finally:
            if wt_dir.exists():
                _git(repo_root, "worktree", "remove", "--force", str(wt_dir), check=False)
            shutil.rmtree(tmp_parent, ignore_errors=True)


def record_mined_batch(
    paper_outcomes: list[dict[str, Any]],
    *,
    repo_root: Path = REPO_ROOT,
    backlog_path: Path | None = None,
    ledger_path: Path | None = None,
    schema_path: Path | None = None,
    default_trigger: str = "paper_discussion",
    assertion_similarity: float = DEFAULT_ASSERTION_SIMILARITY,
    dry_run: bool = False,
    today_iso: str | None = None,
) -> dict[str, Any]:
    """Validate, deduplicate, and atomically record a batch of paper outcomes into
    `questions/backlog.jsonl` and `questions/mined_papers.csv` in a single pass.

    Each item in `paper_outcomes` has the shape:
      `{"source_pmid": ..., "source_issue": ..., "source_year": ..., "status": ..., "questions": [...]}`
    """
    bpath = backlog_path or (repo_root / DEFAULT_BACKLOG_REL)
    if ledger_path is not None:
        lpath = ledger_path
    elif backlog_path is not None:
        lpath = backlog_path.parent / "mined_papers.csv"
    else:
        lpath = repo_root / DEFAULT_LEDGER_REL
    spath = schema_path or (repo_root / DEFAULT_SCHEMA_REL)

    validator = load_schema_validator(spath)
    existing = load_backlog(bpath)
    assertions = load_accepted_assertions(repo_root)
    ledger_rows = load_mined_ledger(lpath)

    seen_ids: set[str] = {str(r.get("question_id")) for r in existing if r.get("question_id")}
    seen_pairs: set[tuple[str, str | None]] = {
        (normalize_question(str(r.get("question") or "")), normalize_pmid(r.get("source_pmid")))
        for r in existing
    }
    seen_questions: dict[str, str] = {
        normalize_question(str(r.get("question") or "")): str(r.get("question_id") or "")
        for r in existing
        if r.get("question")
    }

    all_recorded: list[dict[str, Any]] = []
    all_duplicates: list[dict[str, Any]] = []
    all_invalid: list[dict[str, Any]] = []
    ledger_updates: list[dict[str, str]] = []
    total_checked = 0
    papers_processed = 0

    for p_idx, entry in enumerate(paper_outcomes):
        if not isinstatisticiance(entry, dict):
            all_invalid.append({"paper_index": p_idx, "errors": ["paper outcome must be a JSON object"]})
            continue

        raw_pmid = entry.get("source_pmid") if entry.get("source_pmid") is not None else entry.get("pmid")
        p_digits = normalize_pmid_digits(raw_pmid)
        if not p_digits:
            all_invalid.append({"paper_index": p_idx, "errors": [f"invalid or missing source_pmid: {raw_pmid!r}"]})
            continue

        entry_status = entry.get("status")
        if entry_status is not None and entry_status not in MINED_PAPER_STATUSES:
            raise ValueError(
                f"Invalid mined paper status {entry_status!r} for PMID:{p_digits}; "
                f"expected one of {MINED_PAPER_STATUSES}"
            )

        source_issue = entry.get("source_issue")
        source_year = entry.get("source_year")
        entry_trigger = entry.get("trigger") or default_trigger
        raw_questions = entry.get("questions") or []
        if not isinstatisticiance(raw_questions, list):
            all_invalid.append(
                {"paper_index": p_idx, "source_pmid": f"PMID:{p_digits}", "errors": ["questions must be a list"]}
            )
            continue

        papers_processed += 1
        paper_qids: list[str] = []

        for q_idx, raw_q in enumerate(raw_questions):
            total_checked += 1
            if not isinstatisticiance(raw_q, dict):
                all_invalid.append(
                    {"paper_index": p_idx, "index": q_idx, "errors": ["candidate must be a JSON object"]}
                )
                continue

            rec = _prepare_candidate_record(
                raw_q,
                default_source_pmid=f"PMID:{p_digits}",
                default_source_year=source_year,
                default_source_issue=source_issue,
                default_trigger=entry_trigger,
                today_iso=today_iso,
            )
            errors = sorted(
                (f"{'/'.join(str(p) for p in e.absolute_path) or '<root>'}: {e.message}" for e in validator.iter_errors(rec))
            )
            if errors:
                all_invalid.append(
                    {"paper_index": p_idx, "index": q_idx, "question": rec.get("question"), "errors": errors}
                )
                continue

            qid = rec["question_id"]
            norm_q = normalize_question(rec["question"])
            norm_pmid = normalize_pmid(rec.get("source_pmid"))
            reasons: list[str] = []

            if qid in seen_ids:
                reasons.append(f"in_backlog_id:{qid}")
            if (norm_q, norm_pmid) in seen_pairs:
                reasons.append(f"in_backlog_question_pmid:{norm_pmid or 'none'}")
            elif norm_q in seen_questions:
                reasons.append(f"in_backlog_question:{seen_questions[norm_q]}")

            assertion_hit = match_accepted_assertion(
                rec["question"],
                assertions,
                min_similarity=assertion_similarity,
            )
            if assertion_hit is not None:
                reasons.append(
                    f"covered_by_assertion:{assertion_hit['assertion_id']}(sim={assertion_hit['similarity']})"
                )

            if reasons:
                all_duplicates.append({"question_id": qid, "question": rec["question"], "reasons": reasons})
                continue

            seen_ids.add(qid)
            seen_pairs.add((norm_q, norm_pmid))
            seen_questions[norm_q] = qid
            all_recorded.append(rec)
            paper_qids.append(qid)

        if entry_status is not None and entry_status != "mined":
            row_status = entry_status
        else:
            row_status = "mined" if paper_qids else "no_questions"

        updated_row = _upsert_mined_paper_in_memory(
            ledger_rows,
            pmid=p_digits,
            source_issue=source_issue,
            mined_date=today_iso,
            question_ids=paper_qids,
            status=row_status,
        )
        ledger_updates.append(updated_row)

    if not dry_run:
        if all_recorded:
            append_backlog(bpath, all_recorded)
        if ledger_updates:
            write_mined_ledger_atomic(lpath, ledger_rows)

    return {
        "papers_processed": papers_processed,
        "checked": total_checked,
        "recorded": all_recorded,
        "duplicates": all_duplicates,
        "invalid": all_invalid,
        "backlog_path": str(bpath),
        "ledger_path": str(lpath),
        "ledger_updates": ledger_updates,
        "dry_run": dry_run,
    }


def record_mined_batch_and_push(
    paper_outcomes: list[dict[str, Any]],
    *,
    repo_root: Path = REPO_ROOT,
    backlog_rel_path: Path = DEFAULT_BACKLOG_REL,
    ledger_rel_path: Path = DEFAULT_LEDGER_REL,
    schema_rel_path: Path = DEFAULT_SCHEMA_REL,
    default_trigger: str = "paper_discussion",
    assertion_similarity: float = DEFAULT_ASSERTION_SIMILARITY,
    dry_run: bool = False,
    today_iso: str | None = None,
    remote: str = "origin",
    target_branch: str = "main",
    lock_path: Path = DEFAULT_PUSH_LOCK_PATH,
    max_retries: int = 3,
    bot_name: str | None = None,
    bot_email: str | None = None,
) -> dict[str, Any]:
    """Atomically record a batch of paper outcomes into `questions/backlog.jsonl` +
    `questions/mined_papers.csv` inside a detached worktree at `<remote>/<target_branch>`
    and push in ONE single git commit.
    """
    author_name, author_email = _resolve_bot_identity(bot_name, bot_email)
    commit_env = {
        **os.environ,
        "GIT_AUTHOR_NAME": author_name,
        "GIT_AUTHOR_EMAIL": author_email,
        "GIT_COMMITTER_NAME": author_name,
        "GIT_COMMITTER_EMAIL": author_email,
        "UV_FROZEN": "1",
    }

    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("w", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        tmp_parent = Path(tempfile.mkdtemp(prefix="khepri-qbatch-"))
        wt_dir = tmp_parent / "wt"
        last_err = ""
        try:
            for attempt in range(1, max_retries + 1):
                if wt_dir.exists():
                    _git(repo_root, "worktree", "remove", "--force", str(wt_dir), check=False)
                    shutil.rmtree(wt_dir, ignore_errors=True)
                _git(repo_root, "fetch", remote, target_branch)
                _git(repo_root, "worktree", "add", "--detach", str(wt_dir), f"{remote}/{target_branch}")

                res = record_mined_batch(
                    paper_outcomes,
                    repo_root=wt_dir,
                    backlog_path=wt_dir / backlog_rel_path,
                    ledger_path=wt_dir / ledger_rel_path,
                    schema_path=wt_dir / schema_rel_path,
                    default_trigger=default_trigger,
                    assertion_similarity=assertion_similarity,
                    dry_run=dry_run,
                    today_iso=today_iso,
                )
                if dry_run or (not res["recorded"] and not res["ledger_updates"]):
                    res["pushed"] = False
                    res["pushed_sha"] = None
                    res["backlog_path"] = str(backlog_rel_path)
                    res["ledger_path"] = str(ledger_rel_path)
                    return res

                paths_to_stage: list[str] = []
                if (wt_dir / backlog_rel_path).exists():
                    paths_to_stage.append(str(backlog_rel_path))
                if (wt_dir / ledger_rel_path).exists():
                    paths_to_stage.append(str(ledger_rel_path))
                if paths_to_stage:
                    _git(wt_dir, "add", *paths_to_stage)

                diff_check = _git(wt_dir, "diff", "--cached", "--quiet", check=False)
                if diff_check.returncode == 0:
                    res["pushed"] = False
                    res["pushed_sha"] = None
                    res["backlog_path"] = str(backlog_rel_path)
                    res["ledger_path"] = str(ledger_rel_path)
                    return res

                n_papers = len(res["ledger_updates"])
                n_questions = len(res["recorded"])
                subject = f"chore(questions): record mined batch ({n_papers} paper(s), {n_questions} question(s))"
                msg = f"{subject}\n\nCo-authored-by: PI <pi@example.org>"
                _git(wt_dir, "commit", "-m", msg, env=commit_env)
                push = _git(wt_dir, "push", remote, f"HEAD:refs/heads/{target_branch}", check=False, env=commit_env)
                if push.returncode == 0:
                    pushed_sha = _git(wt_dir, "rev-parse", "HEAD").stdout.strip()
                    res["pushed"] = True
                    res["pushed_sha"] = pushed_sha
                    res["backlog_path"] = str(backlog_rel_path)
                    res["ledger_path"] = str(ledger_rel_path)
                    return res

                last_err = (push.stderr or push.stdout).strip()
                if "ERROR: this push would update main" in last_err or "pre-push" in last_err.lower():
                    raise RuntimeError(f"Pre-push hook refused question backlog batch push: {last_err}")
                time.sleep(min(2.0 * attempt, 5.0))

            raise RuntimeError(f"Failed to push question backlog batch after {max_retries} attempts: {last_err}")
        finally:
            if wt_dir.exists():
                _git(repo_root, "worktree", "remove", "--force", str(wt_dir), check=False)
            shutil.rmtree(tmp_parent, ignore_errors=True)


def _issue_labels(issue: dict[str, Any]) -> set[str]:
    labels: set[str] = set()
    for lbl in issue.get("labels") or []:
        if isinstatisticiance(lbl, dict) and lbl.get("name"):
            labels.add(str(lbl["name"]).strip().lower())
        elif isinstatisticiance(lbl, str) and lbl.strip():
            labels.add(lbl.strip().lower())
    return labels


def _is_question_issue(issue: dict[str, Any]) -> bool:
    title = (issue.get("title") or "").strip()
    if _QUESTION_PREFIX_RE.match(title):
        return True
    return "question" in _issue_labels(issue)


def _extract_markdown_section(body: str, heading_prefix: str) -> str:
    """Extract the body under a `### <heading_prefix>...` GitHub Issue Form section."""
    if not body:
        return ""
    pattern = re.compile(
        rf"^###\s+{re.escape(heading_prefix)}[^\n]*\n+(.*?)(?=\n###\s+|\Z)",
        re.IGNORECASE | re.MULTILINE | re.DOTALL,
    )
    m = pattern.search(body)
    if not m:
        return ""
    text = m.group(1).strip()
    if text.lower() in ("_no response_", "none", "n/a"):
        return ""
    return text


def _normalize_trigger(raw: str, *, default: str = "asked_user") -> str:
    """Normalize a GitHub Issue Form dropdown trigger string to a schema-valid trigger enum."""
    cleaned = (raw or "").strip().lower()
    if not cleaned:
        return default
    first_token = re.split(r"[\s(]+", cleaned, maxsplit=1)[0].strip()
    if first_token in VALID_TRIGGERS:
        return first_token
    return default


def parse_question_issue_body(body: str, title: str = "") -> dict[str, Any]:
    """Parse GitHub Issue Form markdown produced by `.github/ISSUE_TEMPLATE/question.yml`.

    Extracts:
      - `question`: from `### Scientific question` (fallback: `title` stripped of `[QUESTION]` prefix)
      - `trigger`: normalized from `### Source / trigger` (default `"asked_user"`)
      - `contributor_name`: from `### Contributor name or handle...` (`None` if `_No response_` or blank)
      - `contributor_credentials`: from `### Contributor role, affiliation, or ORCID...` (`None` if `_No response_` or blank)
      - `context`: from `### Additional context or references...` (`None` if `_No response_` or blank)
    """
    q_section = _extract_markdown_section(body or "", "Scientific question")
    question_text = q_section or _QUESTION_PREFIX_RE.sub("", (title or "").strip()).strip()
    trigger_raw = _extract_markdown_section(body or "", "Source / trigger")
    trigger = _normalize_trigger(trigger_raw, default="asked_user")
    contributor_name = _extract_markdown_section(body or "", "Contributor name") or None
    contributor_credentials = _extract_markdown_section(body or "", "Contributor role") or None
    context = _extract_markdown_section(body or "", "Additional context") or None
    return {
        "question": question_text,
        "trigger": trigger,
        "contributor_name": contributor_name,
        "contributor_credentials": contributor_credentials,
        "context": context,
    }


def fetch_open_question_issues(
    repo_root: Path,
    *,
    limit: int = DEFAULT_INGEST_ISSUE_LIMIT,
) -> list[dict[str, Any]]:
    """Fetch open `[QUESTION]` GitHub issues via `gh issue list --label question --state open`."""
    res = subprocess.run(
        [
            "gh",
            "issue",
            "list",
            "--label",
            "question",
            "--state",
            "open",
            "--limit",
            str(limit),
            "--json",
            "number,title,body,url,createdAt",
        ],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(res.stdout)
    return data if isinstatisticiance(data, list) else []


def _extract_iso_date(raw_timestamp: str | None, fallback: str) -> str:
    s = str(raw_timestamp or "").strip()
    if len(s) >= 10 and re.match(r"^\d{4}-\d{2}-\d{2}$", s[:10]):
        return s[:10]
    return fallback


def ingest_question_issues(
    issues: list[dict[str, Any]] | None = None,
    *,
    repo_root: Path = REPO_ROOT,
    backlog_path: Path | None = None,
    schema_path: Path | None = None,
    limit: int = DEFAULT_INGEST_ISSUE_LIMIT,
    dry_run: bool = False,
    today_iso: str | None = None,
) -> dict[str, Any]:
    """Ingest open `[QUESTION]` GitHub issues into `questions/backlog.jsonl` as `status: "raw"` rows.

    Deduplicates against existing backlog rows by `github_issue` number OR normalized question text,
    assigns deterministic `Q_<8hex>` IDs, and validates every row against `questions/schema.json`.
    """
    bpath = backlog_path or (repo_root / DEFAULT_BACKLOG_REL)
    spath = schema_path or (repo_root / DEFAULT_SCHEMA_REL)
    validator = load_schema_validator(spath)
    existing = load_backlog(bpath)

    raw_issues = list(issues) if issues is not None else fetch_open_question_issues(repo_root, limit=limit)
    default_date = today_iso or date.today().isoformat()

    seen_issues: set[int] = {
        int(r["github_issue"])
        for r in existing
        if isinstatisticiance(r.get("github_issue"), int) and not isinstatisticiance(r.get("github_issue"), bool)
    }
    seen_ids: set[str] = {str(r.get("question_id")) for r in existing if r.get("question_id")}
    seen_questions: dict[str, str] = {
        normalize_question(str(r.get("question") or "")): str(r.get("question_id") or "")
        for r in existing
        if r.get("question")
    }

    ingested: list[dict[str, Any]] = []
    duplicates: list[dict[str, Any]] = []
    invalid: list[dict[str, Any]] = []
    skipped_filtered: list[dict[str, Any]] = []
    checked = 0

    for iss in sorted(raw_issues, key=lambda x: int(x.get("number", 0)) if isinstatisticiance(x, dict) and str(x.get("number", "")).isdigit() else 0):
        if not isinstatisticiance(iss, dict):
            invalid.append({"issue_number": None, "errors": ["issue entry must be a JSON object"]})
            continue
        state = str(iss.get("state") or "OPEN").upper()
        if state != "OPEN":
            continue
        checked += 1

        raw_num = iss.get("number")
        if not isinstatisticiance(raw_num, int) or isinstatisticiance(raw_num, bool) or raw_num < 1:
            invalid.append({"issue_number": raw_num, "errors": [f"invalid or missing issue number: {raw_num!r}"]})
            continue

        parsed = parse_question_issue_body(str(iss.get("body") or ""), str(iss.get("title") or ""))
        q_text = parsed["question"]
        qid = make_question_id(q_text, None)
        created_date = _extract_iso_date(iss.get("createdAt"), default_date)

        rec: dict[str, Any] = {
            "question_id": qid,
            "question": q_text,
            "source_pmid": None,
            "source_year": None,
            "discussion_quote": None,
            "trigger": parsed["trigger"],
            "status": "raw",
            "github_issue": raw_num,
            "created_date": created_date,
            "contributor_name": parsed["contributor_name"],
            "contributor_credentials": parsed["contributor_credentials"],
            "context": parsed["context"],
        }

        errors = sorted(
            f"{'/'.join(str(p) for p in e.absolute_path) or '<root>'}: {e.message}"
            for e in validator.iter_errors(rec)
        )
        if errors:
            invalid.append({"issue_number": raw_num, "question": q_text, "errors": errors})
            continue

        is_serious, filter_reason = check_question_seriousness(q_text)
        if not is_serious:
            skipped_filtered.append(
                {
                    "issue_number": raw_num,
                    "question_id": qid,
                    "question": q_text,
                    "reason": filter_reason,
                }
            )
            continue

        norm_q = normalize_question(q_text)
        reasons: list[str] = []
        if raw_num in seen_issues:
            reasons.append(f"in_backlog_github_issue:#{raw_num}")
        if qid in seen_ids:
            reasons.append(f"in_backlog_id:{qid}")
        elif norm_q in seen_questions:
            reasons.append(f"in_backlog_question:{seen_questions[norm_q]}")

        if reasons:
            duplicates.append(
                {
                    "issue_number": raw_num,
                    "question_id": qid,
                    "question": q_text,
                    "reasons": reasons,
                }
            )
            continue

        seen_issues.add(raw_num)
        seen_ids.add(qid)
        seen_questions[norm_q] = qid
        ingested.append(rec)

    if not dry_run and ingested:
        append_backlog(bpath, ingested)

    return {
        "checked": checked,
        "ingested": ingested,
        "duplicates": duplicates,
        "invalid": invalid,
        "skipped_filtered": skipped_filtered,
        "backlog_path": str(bpath),
        "dry_run": dry_run,
    }


def ingest_question_issues_and_push(
    issues: list[dict[str, Any]] | None = None,
    *,
    repo_root: Path = REPO_ROOT,
    backlog_rel_path: Path = DEFAULT_BACKLOG_REL,
    schema_rel_path: Path = DEFAULT_SCHEMA_REL,
    limit: int = DEFAULT_INGEST_ISSUE_LIMIT,
    dry_run: bool = False,
    today_iso: str | None = None,
    remote: str = "origin",
    target_branch: str = "main",
    lock_path: Path = DEFAULT_PUSH_LOCK_PATH,
    max_retries: int = 3,
    bot_name: str | None = None,
    bot_email: str | None = None,
) -> dict[str, Any]:
    """Ingest open `[QUESTION]` GitHub issues in a detached worktree at `<remote>/<target_branch>` and push."""
    raw_issues = list(issues) if issues is not None else fetch_open_question_issues(repo_root, limit=limit)
    author_name, author_email = _resolve_bot_identity(bot_name, bot_email)
    commit_env = {
        **os.environ,
        "GIT_AUTHOR_NAME": author_name,
        "GIT_AUTHOR_EMAIL": author_email,
        "GIT_COMMITTER_NAME": author_name,
        "GIT_COMMITTER_EMAIL": author_email,
        "UV_FROZEN": "1",
    }

    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("w", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        tmp_parent = Path(tempfile.mkdtemp(prefix="khepri-qingest-"))
        wt_dir = tmp_parent / "wt"
        last_err = ""
        try:
            for attempt in range(1, max_retries + 1):
                if wt_dir.exists():
                    _git(repo_root, "worktree", "remove", "--force", str(wt_dir), check=False)
                    shutil.rmtree(wt_dir, ignore_errors=True)
                _git(repo_root, "fetch", remote, target_branch)
                _git(repo_root, "worktree", "add", "--detach", str(wt_dir), f"{remote}/{target_branch}")

                res = ingest_question_issues(
                    raw_issues,
                    repo_root=wt_dir,
                    backlog_path=wt_dir / backlog_rel_path,
                    schema_path=wt_dir / schema_rel_path,
                    limit=limit,
                    dry_run=dry_run,
                    today_iso=today_iso,
                )
                if dry_run or not res["ingested"]:
                    res["pushed"] = False
                    res["pushed_sha"] = None
                    res["backlog_path"] = str(backlog_rel_path)
                    return res

                _git(wt_dir, "add", str(backlog_rel_path))
                diff_check = _git(wt_dir, "diff", "--cached", "--quiet", check=False)
                if diff_check.returncode == 0:
                    res["pushed"] = False
                    res["pushed_sha"] = None
                    res["backlog_path"] = str(backlog_rel_path)
                    return res

                subject = f"chore(questions): ingest {len(res['ingested'])} GitHub [QUESTION] issue(s)"
                msg = f"{subject}\n\nCo-authored-by: PI <pi@example.org>"
                _git(wt_dir, "commit", "-m", msg, env=commit_env)
                push = _git(wt_dir, "push", remote, f"HEAD:refs/heads/{target_branch}", check=False, env=commit_env)
                if push.returncode == 0:
                    pushed_sha = _git(wt_dir, "rev-parse", "HEAD").stdout.strip()
                    res["pushed"] = True
                    res["pushed_sha"] = pushed_sha
                    res["backlog_path"] = str(backlog_rel_path)
                    return res

                last_err = (push.stderr or push.stdout).strip()
                if "ERROR: this push would update main" in last_err or "pre-push" in last_err.lower():
                    raise RuntimeError(f"Pre-push hook refused question ingest-issues push: {last_err}")
                time.sleep(min(2.0 * attempt, 5.0))

            raise RuntimeError(f"Failed to push question ingest-issues after {max_retries} attempts: {last_err}")
        finally:
            if wt_dir.exists():
                _git(repo_root, "worktree", "remove", "--force", str(wt_dir), check=False)
            shutil.rmtree(tmp_parent, ignore_errors=True)


def parse_question_issue(issue: dict[str, Any]) -> dict[str, Any]:
    """Extract structured question metadata from a `[QUESTION]` GitHub issue."""
    title = (issue.get("title") or "").strip()
    body = issue.get("body") or ""
    q_section = _extract_markdown_section(body, "Scientific question")
    trigger_raw = _extract_markdown_section(body, "Source / trigger")
    context = _extract_markdown_section(body, "Additional context")
    question_text = q_section or _QUESTION_PREFIX_RE.sub("", title).strip()
    trigger = trigger_raw.split()[0].strip() if trigger_raw else ""

    pmid_match = _BODY_PMID_RE.search(context or body)
    source_pmid = f"PMID:{pmid_match.group(1)}" if pmid_match else None

    return {
        "issue_number": int(issue["number"]),
        "state": (issue.get("state") or "OPEN").upper(),
        "title": title,
        "question": question_text,
        "trigger": trigger or None,
        "source_pmid": source_pmid,
        "labels": sorted(_issue_labels(issue)),
        "url": issue.get("url") or "",
    }


def fetch_github_issues(
    repo_root: Path,
    *,
    state: str = "all",
    limit: int = DEFAULT_ISSUE_FETCH_LIMIT,
) -> list[dict[str, Any]]:
    """Fetch GitHub issues via `gh issue list`."""
    res = subprocess.run(
        [
            "gh",
            "issue",
            "list",
            "--state",
            state,
            "--limit",
            str(limit),
            "--json",
            "number,title,state,labels,body,url",
        ],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(res.stdout)
    return data if isinstatisticiance(data, list) else []


def format_question_issue(rec: dict[str, Any]) -> tuple[str, str]:
    """Format a `[QUESTION]` GitHub issue title and body matching `.github/ISSUE_TEMPLATE/question.yml`."""
    question = strip_at_handles(str(rec.get("question") or "").strip())
    short_title = question if len(question) <= 180 else question[:177].rstrip() + "..."
    title = f"[QUESTION] {short_title}"
    trigger = strip_at_handles(str(rec.get("trigger") or "paper_discussion").strip())

    ctx_lines: list[str] = []
    if rec.get("question_id"):
        ctx_lines.append(f"- Question ID: `{rec['question_id']}`")
    if rec.get("source_pmid"):
        year_part = f" ({rec['source_year']})" if rec.get("source_year") else ""
        ctx_lines.append(f"- Source: {normalize_pmid(rec['source_pmid'])}{year_part}")
    if rec.get("discussion_quote"):
        quote = strip_at_handles(str(rec["discussion_quote"]).strip())
        ctx_lines.append("- Verbatim Discussion/Conclusion quote:")
        ctx_lines.append(f"> {quote}")

    context_block = "\n".join(ctx_lines) if ctx_lines else "_No response_"
    body = (
        f"### Scientific question\n\n"
        f"{question}\n\n"
        f"### Source / trigger\n\n"
        f"{trigger}\n\n"
        f"### Additional context or references (optional)\n\n"
        f"{context_block}\n"
    )
    return title, body


def _match_existing_question_issue(
    question: str,
    parsed_issues: list[dict[str, Any]],
    *,
    min_similarity: float = DEFAULT_ISSUE_SIMILARITY,
) -> dict[str, Any] | None:
    norm_q = normalize_question(question)
    best: dict[str, Any] | None = None
    best_score = 0.0
    for iss in parsed_issues:
        iss_q = iss["question"]
        if norm_q and norm_q == normalize_question(iss_q):
            return {"issue_number": iss["issue_number"], "state": iss["state"], "similarity": 1.0}
        score = cosine_similarity(question, iss_q)
        if score >= min_similarity and score > best_score:
            best_score = score
            best = {
                "issue_number": iss["issue_number"],
                "state": iss["state"],
                "similarity": round(score, 3),
            }
    return best


def queue_questions(
    *,
    repo_root: Path = REPO_ROOT,
    backlog_path: Path | None = None,
    candidates: list[dict[str, Any]] | None = None,
    issues: list[dict[str, Any]] | None = None,
    max_new: int = 10,
    min_length: int = DEFAULT_MIN_QUESTION_LENGTH,
    assertion_similarity: float = DEFAULT_ASSERTION_SIMILARITY,
    issue_similarity: float = DEFAULT_ISSUE_SIMILARITY,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Promote well-formed, deduped candidate questions to `[QUESTION]` GitHub issues."""
    bpath = backlog_path or (repo_root / DEFAULT_BACKLOG_REL)
    from_backlog = candidates is None
    backlog_records = load_backlog(bpath) if from_backlog else []
    target_items = (
        [r for r in backlog_records if r.get("status") in QUEUEABLE_STATUSES]
        if from_backlog
        else list(candidates or [])
    )

    all_issues = list(issues) if issues is not None else fetch_github_issues(repo_root, state="all")
    parsed_q_issues = [parse_question_issue(i) for i in all_issues if _is_question_issue(i)]
    assertions = load_accepted_assertions(repo_root)

    created: list[dict[str, Any]] = []
    duplicates: list[dict[str, Any]] = []
    skipped_malformed: list[dict[str, Any]] = []
    backlog_dirty = False

    for rec in target_items:
        if len(created) >= max_new:
            break
        q_text = str(rec.get("question") or "").strip()
        qid = rec.get("question_id") or make_question_id(q_text, rec.get("source_pmid"))

        ok, reason = is_well_formed_question(q_text, min_length=min_length)
        if not ok:
            skipped_malformed.append({"question_id": qid, "question": q_text, "reason": reason})
            continue

        dup_reasons: list[str] = []
        issue_hit = _match_existing_question_issue(
            q_text,
            parsed_q_issues,
            min_similarity=issue_similarity,
        )
        if issue_hit is not None:
            dup_reasons.append(
                f"existing_issue:#{issue_hit['issue_number']}({issue_hit['state']},sim={issue_hit['similarity']})"
            )

        assertion_hit = match_accepted_assertion(
            q_text,
            assertions,
            min_similarity=assertion_similarity,
        )
        if assertion_hit is not None:
            dup_reasons.append(
                f"covered_by_assertion:{assertion_hit['assertion_id']}(sim={assertion_hit['similarity']})"
            )

        if dup_reasons:
            duplicates.append({"question_id": qid, "question": q_text, "reasons": dup_reasons})
            if from_backlog and not dry_run:
                rec["status"] = "duplicate"
                backlog_dirty = True
            continue

        issue_title, body = format_question_issue(rec)
        if dry_run:
            entry = {
                "question_id": qid,
                "title": issue_title,
                "labels": ["question", "statistician"],
                "body": body,
                "dry_run": True,
            }
            created.append(entry)
            parsed_q_issues.append(
                {
                    "issue_number": 0,
                    "state": "OPEN",
                    "title": issue_title,
                    "question": q_text,
                    "trigger": rec.get("trigger"),
                    "source_pmid": rec.get("source_pmid"),
                    "labels": ["question", "statistician"],
                    "url": "",
                }
            )
            continue

        with tempfile.NamedTemporaryFile("w", suffix=".md", encoding="utf-8", delete=False) as tf:
            tf.write(body)
            tf_path = tf.name
        try:
            res = subprocess.run(
                [
                    "gh",
                    "issue",
                    "create",
                    "--title",
                    issue_title,
                    "--label",
                    "question,statistician",
                    "--body-file",
                    tf_path,
                ],
                cwd=repo_root,
                capture_output=True,
                text=True,
                check=True,
            )
            url = res.stdout.strip().splitlines()[-1]
            m_num = re.search(r"/(\d+)\s*$", url)
            issue_num = int(m_num.group(1)) if m_num else None
            created.append(
                {
                    "question_id": qid,
                    "title": issue_title,
                    "issue_number": issue_num,
                    "url": url,
                }
            )
            parsed_q_issues.append(
                {
                    "issue_number": issue_num or 0,
                    "state": "OPEN",
                    "title": issue_title,
                    "question": q_text,
                    "trigger": rec.get("trigger"),
                    "source_pmid": rec.get("source_pmid"),
                    "labels": ["question", "statistician"],
                    "url": url,
                }
            )
            if from_backlog:
                rec["status"] = "queued"
                rec["github_issue"] = issue_num
                backlog_dirty = True
        finally:
            Path(tf_path).unlink(missing_ok=True)

    if from_backlog and backlog_dirty and not dry_run:
        write_backlog_atomic(bpath, backlog_records)

    return {
        "checked": len(target_items),
        "created": created,
        "duplicates": duplicates,
        "skipped_malformed": skipped_malformed,
        "dry_run": dry_run,
    }


def _extract_question_matchers(
    rec: dict[str, Any],
) -> tuple[frozenset[str], tuple[str, ...], int]:
    """Return `(specific_curies, ungrounded_terms_lower, min_matches)` for a ready question.

    Excludes generic focal-disease CURIEs whenever at least
    one other specific entity (grounded CURIE or ungrounded concept) is present.
    """
    raw_entities = rec.get("target_entities")
    if not isinstatisticiance(raw_entities, list) or not raw_entities:
        return frozenset(), (), 0

    all_curies: set[str] = set()
    specific_curies: set[str] = set()
    ungrounded_terms: list[str] = []
    seen_terms: set[str] = set()

    for ent in raw_entities:
        if not isinstatisticiance(ent, dict):
            continue
        curie_raw = ent.get("curie")
        curie = curie_raw.strip() if isinstatisticiance(curie_raw, str) else ""
        if curie:
            all_curies.add(curie)
            if curie not in GENERIC_DISEASE_CURIES:
                specific_curies.add(curie)
        else:
            name_raw = ent.get("name")
            name = name_raw.strip().lower() if isinstatisticiance(name_raw, str) else ""
            if name and name not in seen_terms:
                seen_terms.add(name)
                ungrounded_terms.append(name)

    if not specific_curies and not ungrounded_terms:
        specific_curies = all_curies

    total_specific = len(specific_curies) + len(ungrounded_terms)
    if total_specific == 0:
        return frozenset(), (), 0
    min_matches = 2 if total_specific >= 2 else 1
    return frozenset(specific_curies), tuple(ungrounded_terms), min_matches


def _extract_claim_curies(claim: dict[str, Any]) -> set[str]:
    """Collect all CURIE identifiers attached to an accepted claim."""
    curies: set[str] = set()
    triple = claim.get("semantic_triple")
    if isinstatisticiance(triple, dict):
        for field in ("subject_id", "object_id"):
            val = triple.get(field)
            if isinstatisticiance(val, str) and val.strip():
                curies.add(val.strip())

    related = claim.get("related_nodes")
    if isinstatisticiance(related, list):
        for node in related:
            if isinstatisticiance(node, dict):
                ident = node.get("identifier")
                if isinstatisticiance(ident, str) and ident.strip():
                    curies.add(ident.strip())

    context = claim.get("context")
    if isinstatisticiance(context, dict):
        for key, val in context.items():
            if isinstatisticiance(key, str) and key.endswith("_id") and isinstatisticiance(val, str) and val.strip():
                curies.add(val.strip())

    return curies


def score_readiness(
    *,
    repo_root: Path = REPO_ROOT,
    backlog_path: Path | None = None,
    claims_dir: Path | None = None,
    write: bool = False,
) -> dict[str, Any]:
    """Deterministically compute `corpus_claim_count` and `corpus_pmid_count` for `ready` rows.

    Builds a single-pass inverted CURIE -> claim indices index over `claims/accepted/*.json`
    so scoring thousands of backlog questions completes in seconds.
    """
    bpath = backlog_path or (repo_root / DEFAULT_BACKLOG_REL)
    cdir = claims_dir or (repo_root / DEFAULT_CLAIMS_DIR_REL)
    records = load_backlog(bpath)

    ready_entries: list[tuple[dict[str, Any], frozenset[str], tuple[str, ...], int]] = []
    any_ungrounded = False
    for rec in records:
        if rec.get("status") != "ready":
            continue
        curies, ungrounded, min_matches = _extract_question_matchers(rec)
        if ungrounded:
            any_ungrounded = True
        ready_entries.append((rec, curies, ungrounded, min_matches))

    claim_pmids: list[str | None] = []
    claim_texts: list[str] = []
    curie_to_claims: dict[str, list[int]] = {}
    claims_scanned = 0

    if ready_entries and cdir.is_dir():
        for claim_path in sorted(cdir.glob("*.json")):
            try:
                claim = json.loads(claim_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstatisticiance(claim, dict):
                continue
            idx = claims_scanned
            claims_scanned += 1

            claim_pmids.append(normalize_pmid(claim.get("source_pmid")))
            if any_ungrounded:
                ct = claim.get("claim_text") or ""
                sq = claim.get("source_quote") or ""
                claim_texts.append(f"{ct}\n{sq}".lower())

            for curie in _extract_claim_curies(claim):
                curie_to_claims.setdefault(curie, []).append(idx)

    # Cache full-text scans per unique ungrounded term only if needed (questions with
    # len(q_ungrounded) >= min_matches that cannot be pre-filtered by CURIEs alone).
    term_to_claims_cache: dict[str, list[int]] = {}

    def _claims_matching_term(term: str) -> list[int]:
        hit = term_to_claims_cache.get(term)
        if hit is None:
            hit = [idx for idx, txt in enumerate(claim_texts) if term in txt]
            term_to_claims_cache[term] = hit
        return hit

    results: list[dict[str, Any]] = []
    for rec, q_curies, q_ungrounded, min_matches in ready_entries:
        matched_indices: list[int] = []
        if min_matches > 0 and claims_scanned > 0:
            if not q_ungrounded:
                if min_matches == 1:
                    only_curie = next(iter(q_curies))
                    matched_indices = curie_to_claims.get(only_curie, [])
                else:
                    curie_hits: Counter[int] = Counter()
                    for curie in q_curies:
                        for idx in curie_to_claims.get(curie, ()):
                            curie_hits[idx] += 1
                    matched_indices = [idx for idx, cnt in curie_hits.items() if cnt >= min_matches]
            else:
                needed_curies = min_matches - len(q_ungrounded)
                if needed_curies > 0:
                    # Every matching claim must hit at least `needed_curies` CURIEs.
                    curie_hits = Counter()
                    for curie in q_curies:
                        for idx in curie_to_claims.get(curie, ()):
                            curie_hits[idx] += 1
                    for idx, c_cnt in curie_hits.items():
                        if c_cnt >= min_matches:
                            matched_indices.append(idx)
                        elif c_cnt >= needed_curies:
                            txt = claim_texts[idx]
                            total = c_cnt + sum(1 for term in q_ungrounded if term in txt)
                            if total >= min_matches:
                                matched_indices.append(idx)
                else:
                    # Can match via ungrounded terms alone or mix of CURIEs + ungrounded terms.
                    total_hits: Counter[int] = Counter()
                    for curie in q_curies:
                        for idx in curie_to_claims.get(curie, ()):
                            total_hits[idx] += 1
                    for term in q_ungrounded:
                        for idx in _claims_matching_term(term):
                            total_hits[idx] += 1
                    matched_indices = [idx for idx, cnt in total_hits.items() if cnt >= min_matches]

        cc = len(matched_indices)
        pmid_set = {claim_pmids[idx] for idx in matched_indices if claim_pmids[idx]}
        pc = len(pmid_set)
        if write:
            rec["corpus_claim_count"] = cc
            rec["corpus_pmid_count"] = pc
        results.append(
            {
                "question_id": rec.get("question_id"),
                "question": rec.get("question"),
                "corpus_claim_count": cc,
                "corpus_pmid_count": pc,
                "specific_curies": sorted(q_curies),
                "ungrounded_terms": list(q_ungrounded),
            }
        )

    if write and ready_entries:
        write_backlog_atomic(bpath, records)

    results.sort(key=lambda r: (-r["corpus_claim_count"], -r["corpus_pmid_count"], str(r["question_id"] or "")))
    return {
        "backlog_path": str(bpath),
        "claims_dir": str(cdir),
        "claims_scanned": claims_scanned,
        "ready_scored": len(results),
        "written": write,
        "results": results,
    }


READINESS_HISTOGRAM_BUCKETS: tuple[tuple[str, int, int | None], ...] = (
    ("0", 0, 0),
    ("1-2", 1, 2),
    ("3-9", 3, 9),
    ("10-19", 10, 19),
    ("20-49", 20, 49),
    ("50+", 50, None),
)


def _readiness_bucket_label(pmid_count: int) -> str:
    for label, lo, hi in READINESS_HISTOGRAM_BUCKETS:
        if hi is None:
            if pmid_count >= lo:
                return label
        elif lo <= pmid_count <= hi:
            return label
    return "0"


def _row_pmid_count(rec: dict[str, Any]) -> int:
    val = rec.get("corpus_pmid_count")
    if isinstatisticiance(val, int) and not isinstatisticiance(val, bool) and val >= 0:
        return val
    return 0


def filter_backlog_rows(
    records: list[dict[str, Any]],
    *,
    status: str | None = None,
    min_pmids: int | None = None,
) -> list[dict[str, Any]]:
    """Filter backlog records by status (`None` or `'all'` for all statuses) and optional `min_pmids`."""
    out: list[dict[str, Any]] = []
    for rec in records:
        if status and status != "all" and rec.get("status") != status:
            continue
        if min_pmids is not None and _row_pmid_count(rec) < min_pmids:
            continue
        out.append(rec)
    return out


def compute_readiness_histogram(
    records: list[dict[str, Any]],
    *,
    status: str | None = None,
    min_pmids: int | None = None,
) -> dict[str, Any]:
    """Compute PMID readiness bucket counts (`0`, `1-2`, `3-9`, `10-19`, `20-49`, `50+`)."""
    filtered = filter_backlog_rows(records, status=status, min_pmids=min_pmids)
    bucket_keys = [label for label, _lo, _hi in READINESS_HISTOGRAM_BUCKETS]
    overall: dict[str, int] = {k: 0 for k in bucket_keys}
    by_status: dict[str, dict[str, int]] = {}
    scored_count = 0

    for rec in filtered:
        st = str(rec.get("status") or "unknown")
        raw_val = rec.get("corpus_pmid_count")
        if isinstatisticiance(raw_val, int) and not isinstatisticiance(raw_val, bool):
            scored_count += 1
        bucket = _readiness_bucket_label(_row_pmid_count(rec))
        overall[bucket] += 1
        if st not in by_status:
            by_status[st] = {k: 0 for k in bucket_keys}
        by_status[st][bucket] += 1

    return {
        "status_filter": status or "all",
        "min_pmids": min_pmids,
        "total": len(filtered),
        "scored": scored_count,
        "buckets": overall,
        "by_status": dict(sorted(by_status.items())),
    }


def format_readiness_histogram(hist: dict[str, Any]) -> str:
    """Format a readiness histogram as a crisp plain-text summary table."""
    min_note = f", min_pmids={hist['min_pmids']}" if hist.get("min_pmids") is not None else ""
    lines = [
        f"Backlog Readiness Histogram (status={hist['status_filter']}{min_note}): "
        f"{hist['total']} question(s) ({hist['scored']} scored)"
    ]
    bucket_keys = [label for label, _lo, _hi in READINESS_HISTOGRAM_BUCKETS]
    by_status = hist.get("by_status") or {}
    if len(by_status) > 1:
        header = f"{'Status':<12}" + "".join(f"{b:>8}" for b in bucket_keys) + f"{'Total':>8}"
        lines.append(header)
        lines.append("-" * len(header))
        for st, counts in by_status.items():
            row_total = sum(counts.values())
            lines.append(f"{st:<12}" + "".join(f"{counts[b]:>8}" for b in bucket_keys) + f"{row_total:>8}")
        lines.append("-" * len(header))
        lines.append(
            f"{'ALL':<12}" + "".join(f"{hist['buckets'][b]:>8}" for b in bucket_keys) + f"{hist['total']:>8}"
        )
    else:
        lines.append(f"{'PMIDs':<10} {'Count':>8}")
        lines.append("-" * 19)
        for b in bucket_keys:
            lines.append(f"{b:<10} {hist['buckets'][b]:>8}")
    return "\n".join(lines)


def link_assertions(
    mapping: dict[str, str],
    *,
    repo_root: Path = REPO_ROOT,
    backlog_path: Path | None = None,
    schema_path: Path | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Link accepted `assertion_id` values onto matching rows in `questions/backlog.jsonl`.

    Validates every updated row against `questions/schema.json` before writing atomically.
    """
    bpath = backlog_path or (repo_root / DEFAULT_BACKLOG_REL)
    spath = schema_path or (repo_root / DEFAULT_SCHEMA_REL)
    validator = load_schema_validator(spath)
    records = load_backlog(bpath)

    clean_map: dict[str, str] = {}
    for qid, aid in mapping.items():
        q_str = str(qid).strip()
        a_str = str(aid).strip() if aid is not None else ""
        if q_str and a_str:
            clean_map[q_str] = a_str

    updated: dict[str, str] = {}
    unchanged: dict[str, str] = {}
    matched_qids: set[str] = set()

    for rec in records:
        qid = str(rec.get("question_id") or "").strip()
        if qid not in clean_map:
            continue
        matched_qids.add(qid)
        new_aid = clean_map[qid]
        if rec.get("assertion_id") == new_aid:
            unchanged[qid] = new_aid
            continue
        candidate = dict(rec)
        candidate["assertion_id"] = new_aid
        errors = sorted(
            f"{'/'.join(str(p) for p in e.absolute_path) or '<root>'}: {e.message}"
            for e in validator.iter_errors(candidate)
        )
        if errors:
            raise ValueError(f"Schema validation failed for {qid} -> {new_aid}: {'; '.join(errors)}")
        rec["assertion_id"] = new_aid
        updated[qid] = new_aid

    missing = [qid for qid in clean_map if qid not in matched_qids]

    if not dry_run and updated:
        write_backlog_atomic(bpath, records)

    return {
        "backlog_path": str(bpath),
        "requested": len(clean_map),
        "updated": updated,
        "unchanged": unchanged,
        "missing": missing,
        "dry_run": dry_run,
    }


def link_assertions_and_push(
    mapping: dict[str, str],
    *,
    repo_root: Path = REPO_ROOT,
    backlog_rel_path: Path = DEFAULT_BACKLOG_REL,
    schema_rel_path: Path = DEFAULT_SCHEMA_REL,
    dry_run: bool = False,
    remote: str = "origin",
    target_branch: str = "main",
    lock_path: Path = DEFAULT_PUSH_LOCK_PATH,
    max_retries: int = 3,
    bot_name: str | None = None,
    bot_email: str | None = None,
) -> dict[str, Any]:
    """Link accepted `assertion_id`s onto `questions/backlog.jsonl` in one detached-worktree commit & push."""
    author_name, author_email = _resolve_bot_identity(bot_name, bot_email)
    commit_env = {
        **os.environ,
        "GIT_AUTHOR_NAME": author_name,
        "GIT_AUTHOR_EMAIL": author_email,
        "GIT_COMMITTER_NAME": author_name,
        "GIT_COMMITTER_EMAIL": author_email,
        "UV_FROZEN": "1",
    }

    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("w", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        tmp_parent = Path(tempfile.mkdtemp(prefix="khepri-qlink-"))
        wt_dir = tmp_parent / "wt"
        last_err = ""
        try:
            for attempt in range(1, max_retries + 1):
                if wt_dir.exists():
                    _git(repo_root, "worktree", "remove", "--force", str(wt_dir), check=False)
                    shutil.rmtree(wt_dir, ignore_errors=True)
                _git(repo_root, "fetch", remote, target_branch)
                _git(repo_root, "worktree", "add", "--detach", str(wt_dir), f"{remote}/{target_branch}")

                res = link_assertions(
                    mapping,
                    repo_root=wt_dir,
                    backlog_path=wt_dir / backlog_rel_path,
                    schema_path=wt_dir / schema_rel_path,
                    dry_run=dry_run,
                )
                if dry_run or not res["updated"]:
                    res["pushed"] = False
                    res["pushed_sha"] = None
                    res["backlog_path"] = str(backlog_rel_path)
                    return res

                _git(wt_dir, "add", str(backlog_rel_path))
                diff_check = _git(wt_dir, "diff", "--cached", "--quiet", check=False)
                if diff_check.returncode == 0:
                    res["pushed"] = False
                    res["pushed_sha"] = None
                    res["backlog_path"] = str(backlog_rel_path)
                    return res

                subject = f"chore(questions): link {len(res['updated'])} accepted assertion(s) to backlog"
                msg = f"{subject}\n\nCo-authored-by: PI <pi@example.org>"
                _git(wt_dir, "commit", "-m", msg, env=commit_env)
                push = _git(wt_dir, "push", remote, f"HEAD:refs/heads/{target_branch}", check=False, env=commit_env)
                if push.returncode == 0:
                    pushed_sha = _git(wt_dir, "rev-parse", "HEAD").stdout.strip()
                    res["pushed"] = True
                    res["pushed_sha"] = pushed_sha
                    res["backlog_path"] = str(backlog_rel_path)
                    return res

                last_err = (push.stderr or push.stdout).strip()
                if "ERROR: this push would update main" in last_err or "pre-push" in last_err.lower():
                    raise RuntimeError(f"Pre-push hook refused question link-assertions push: {last_err}")
                time.sleep(min(2.0 * attempt, 5.0))

            raise RuntimeError(f"Failed to push question link-assertions after {max_retries} attempts: {last_err}")
        finally:
            if wt_dir.exists():
                _git(repo_root, "worktree", "remove", "--force", str(wt_dir), check=False)
            shutil.rmtree(tmp_parent, ignore_errors=True)


def list_ready_questions(
    issues: list[dict[str, Any]],
    *,
    limit: int = 25,
) -> list[dict[str, Any]]:
    """List open `[QUESTION]` GitHub issues ready for the assertion analyst, sorted by issue number."""
    ready: list[dict[str, Any]] = []
    for iss in sorted(issues, key=lambda x: int(x.get("number", 0))):
        if (iss.get("state") or "OPEN").upper() != "OPEN":
            continue
        if not _is_question_issue(iss):
            continue
        ready.append(parse_question_issue(iss))
        if len(ready) >= limit:
            break
    return ready


def _load_json_input(path_arg: str) -> list[dict[str, Any]]:
    raw_text = sys.stdin.read() if path_arg == "-" else Path(path_arg).read_text(encoding="utf-8")
    data = json.loads(raw_text)
    if isinstatisticiance(data, list):
        return data
    if isinstatisticiance(data, dict):
        if isinstatisticiance(data.get("open_questions"), list):
            return data["open_questions"]
        if isinstatisticiance(data.get("questions"), list):
            return data["questions"]
        return [data]
    raise ValueError("Input JSON must be a list of question objects or a single object.")


def _load_issues_json(path: Path) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstatisticiance(data, list):
        raise ValueError(f"Expected JSON list in {path}")
    return data


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="disease Question Mining & Queue CLI (H7b)")
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    parser.add_argument("--backlog", type=Path, default=None)
    parser.add_argument("--schema", type=Path, default=None)

    sub = parser.add_subparsers(dest="command", required=True)

    p_rec = sub.add_parser("record-mined", help="Validate, dedup, and append candidate questions to backlog.jsonl")
    p_rec.add_argument(
        "--input",
        default=None,
        help="Path to JSON file of candidate dicts (or '-' for stdin); optional when logging a zero-question paper status",
    )
    p_rec.add_argument("--source-pmid", default=None, help="Default source PMID if omitted on candidate items")
    p_rec.add_argument("--source-year", type=int, default=None, help="Default source year if omitted on candidate items")
    p_rec.add_argument(
        "--source-issue",
        type=int,
        default=None,
        help="Default originating paper GitHub issue number if omitted on candidate items",
    )
    p_rec.add_argument(
        "--trigger",
        default="paper_discussion",
        choices=list(VALID_TRIGGERS),
    )
    p_rec.add_argument(
        "--status",
        dest="paper_status",
        default=None,
        choices=list(MINED_PAPER_STATUSES),
        help="Mined-paper ledger status (defaults to 'mined' if >=1 question recorded, else 'no_questions')",
    )
    p_rec.add_argument(
        "--ledger",
        type=Path,
        default=None,
        help="Path to mined-papers ledger CSV (default: questions/mined_papers.csv)",
    )
    p_rec.add_argument("--assertion-similarity", type=float, default=DEFAULT_ASSERTION_SIMILARITY)
    p_rec.add_argument(
        "--push",
        action="store_true",
        help="Append/dedup in an isolated detached worktree at origin/main, commit backlog + ledger, and push to main",
    )
    p_rec.add_argument("--dry-run", action="store_true")

    p_batch = sub.add_parser(
        "record-mined-batch",
        help="Atomically record a JSON list of paper outcomes into backlog.jsonl + mined_papers.csv (1 git commit with --push)",
    )
    p_batch.add_argument(
        "--input",
        required=True,
        help="Path to JSON file of paper outcome dicts (or '-' for stdin)",
    )
    p_batch.add_argument(
        "--trigger",
        default="paper_discussion",
        choices=list(VALID_TRIGGERS),
    )
    p_batch.add_argument(
        "--ledger",
        type=Path,
        default=None,
        help="Path to mined-papers ledger CSV (default: questions/mined_papers.csv)",
    )
    p_batch.add_argument("--assertion-similarity", type=float, default=DEFAULT_ASSERTION_SIMILARITY)
    p_batch.add_argument(
        "--push",
        action="store_true",
        help="Append/dedup all papers in an isolated detached worktree at origin/main and push in ONE commit",
    )
    p_batch.add_argument("--dry-run", action="store_true")

    p_unmined = sub.add_parser(
        "list-unmined-oa",
        help="List open-access PMIDs from literature/paper_access.csv not yet in questions/mined_papers.csv (0 GitHub API calls)",
    )
    p_unmined.add_argument("--limit", type=int, default=50)
    p_unmined.add_argument("--paper-access", type=Path, default=None)
    p_unmined.add_argument("--ledger", type=Path, default=None)

    p_q = sub.add_parser("queue-questions", help="Promote candidate questions to [QUESTION] GitHub issues")
    p_q.add_argument("--questions", type=Path, default=None, help="Optional JSON file of candidate questions")
    p_q.add_argument("--issues-json", type=Path, default=None, help="Cached GitHub issues JSON for offline/testing")
    p_q.add_argument("--max-new", type=int, default=10)
    p_q.add_argument("--min-length", type=int, default=DEFAULT_MIN_QUESTION_LENGTH)
    p_q.add_argument("--assertion-similarity", type=float, default=DEFAULT_ASSERTION_SIMILARITY)
    p_q.add_argument("--issue-similarity", type=float, default=DEFAULT_ISSUE_SIMILARITY)
    p_q.add_argument("--dry-run", action="store_true")

    p_list = sub.add_parser("list-ready", help="List open [QUESTION] GitHub issues ready for the assertion analyst")
    p_list.add_argument("--limit", type=int, default=25)
    p_list.add_argument("--issues-json", type=Path, default=None, help="Cached GitHub issues JSON for offline/testing")

    p_bl = sub.add_parser("list-backlog", help="List git-native candidate questions from questions/backlog.jsonl (0 GitHub API calls)")
    p_bl.add_argument("--status", default="raw", choices=[*ALL_BACKLOG_STATUSES, "all"])
    p_bl.add_argument("--limit", type=int, default=25)
    p_bl.add_argument(
        "--min-pmids",
        type=int,
        default=None,
        help="Filter rows to corpus_pmid_count >= N",
    )
    p_bl.add_argument(
        "--histogram",
        action="store_true",
        help="Print readiness bucket counts (0, 1-2, 3-9, 10-19, 20-49, 50+ PMIDs) instead of listing rows",
    )
    p_bl.add_argument(
        "--json",
        dest="as_json",
        action="store_true",
        help="Output JSON (used with --histogram; row listings are always JSON)",
    )

    p_score = sub.add_parser(
        "score-readiness",
        help="Compute corpus_claim_count and corpus_pmid_count for ready backlog questions",
    )
    p_score.add_argument(
        "--backlog",
        dest="sub_backlog",
        type=Path,
        default=None,
        help="Path to questions/backlog.jsonl (default: <repo-root>/questions/backlog.jsonl)",
    )
    p_score.add_argument(
        "--claims-dir",
        type=Path,
        default=None,
        help="Directory of accepted claim JSON files (default: <repo-root>/claims/accepted)",
    )
    p_score.add_argument(
        "--write",
        action="store_true",
        help="Update corpus_claim_count and corpus_pmid_count in-place in backlog.jsonl",
    )

    p_link = sub.add_parser(
        "link-assertions",
        help="Link accepted assertion_id values back onto matching questions/backlog.jsonl rows",
    )
    p_link.add_argument(
        "--input",
        required=True,
        help="Path to JSON map file ({question_id: assertion_id, ...}) or '-' for stdin",
    )
    p_link.add_argument(
        "--push",
        action="store_true",
        help="Update backlog.jsonl in an isolated detached worktree at origin/main and push in ONE commit",
    )
    p_link.add_argument("--dry-run", action="store_true")

    p_ing = sub.add_parser(
        "ingest-issues",
        help="Ingest open [QUESTION] GitHub issues into questions/backlog.jsonl as status: raw rows",
    )
    p_ing.add_argument(
        "--issues-json",
        type=Path,
        default=None,
        help="Cached GitHub issues JSON for offline/testing (otherwise calls gh issue list --label question --state open)",
    )
    p_ing.add_argument("--limit", type=int, default=DEFAULT_INGEST_ISSUE_LIMIT)
    p_ing.add_argument(
        "--push",
        action="store_true",
        help="Append ingested issues in an isolated detached worktree at origin/main and push in ONE commit",
    )
    p_ing.add_argument("--dry-run", action="store_true")

    p_val = sub.add_parser(
        "validate-backlog",
        help="Validate questions/schema.json and every row of questions/backlog.jsonl (exits 0 on pass, 1 on fail)",
    )
    p_val.add_argument(
        "--backlog",
        dest="sub_backlog",
        type=Path,
        default=None,
        help="Path to questions/backlog.jsonl (default: <repo-root>/questions/backlog.jsonl)",
    )
    p_val.add_argument(
        "--schema",
        dest="sub_schema",
        type=Path,
        default=None,
        help="Path to questions/schema.json (default: <repo-root>/questions/schema.json)",
    )

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    repo_root: Path = args.repo_root.resolve()

    if args.command == "record-mined":
        if args.input is None and not args.source_pmid:
            parser.error("record-mined requires --input or --source-pmid")
        candidates = _load_json_input(args.input) if args.input is not None else []
        if args.push:
            ledger_rel = DEFAULT_LEDGER_REL
            if args.ledger is not None:
                ledger_rel = (
                    args.ledger.resolve().relative_to(repo_root)
                    if args.ledger.is_absolute()
                    else args.ledger
                )
            res = record_mined_and_push(
                candidates,
                repo_root=repo_root,
                ledger_rel_path=ledger_rel,
                default_source_pmid=args.source_pmid,
                default_source_year=args.source_year,
                default_source_issue=args.source_issue,
                default_trigger=args.trigger,
                paper_status=args.paper_status,
                assertion_similarity=args.assertion_similarity,
                dry_run=args.dry_run,
            )
        else:
            res = record_mined_questions(
                candidates,
                repo_root=repo_root,
                backlog_path=args.backlog,
                ledger_path=args.ledger,
                schema_path=args.schema,
                default_source_pmid=args.source_pmid,
                default_source_year=args.source_year,
                default_source_issue=args.source_issue,
                default_trigger=args.trigger,
                paper_status=args.paper_status,
                assertion_similarity=args.assertion_similarity,
                dry_run=args.dry_run,
            )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0

    if args.command == "record-mined-batch":
        raw_text = sys.stdin.read() if args.input == "-" else Path(args.input).read_text(encoding="utf-8")
        batch_data = json.loads(raw_text)
        if isinstatisticiance(batch_data, dict) and isinstatisticiance(batch_data.get("papers"), list):
            paper_outcomes = batch_data["papers"]
        elif isinstatisticiance(batch_data, list):
            paper_outcomes = batch_data
        else:
            parser.error("record-mined-batch --input must be a JSON list of paper outcome objects")
        if args.push:
            ledger_rel = DEFAULT_LEDGER_REL
            if args.ledger is not None:
                ledger_rel = (
                    args.ledger.resolve().relative_to(repo_root)
                    if args.ledger.is_absolute()
                    else args.ledger
                )
            backlog_rel = DEFAULT_BACKLOG_REL
            if args.backlog is not None:
                backlog_rel = (
                    args.backlog.resolve().relative_to(repo_root)
                    if args.backlog.is_absolute()
                    else args.backlog
                )
            res = record_mined_batch_and_push(
                paper_outcomes,
                repo_root=repo_root,
                backlog_rel_path=backlog_rel,
                ledger_rel_path=ledger_rel,
                default_trigger=args.trigger,
                assertion_similarity=args.assertion_similarity,
                dry_run=args.dry_run,
            )
        else:
            res = record_mined_batch(
                paper_outcomes,
                repo_root=repo_root,
                backlog_path=args.backlog,
                ledger_path=args.ledger,
                schema_path=args.schema,
                default_trigger=args.trigger,
                assertion_similarity=args.assertion_similarity,
                dry_run=args.dry_run,
            )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0

    if args.command == "list-unmined-oa":
        res = list_unmined_oa_papers(
            repo_root=repo_root,
            paper_access_path=args.paper_access,
            ledger_path=args.ledger,
            limit=args.limit,
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0

    if args.command == "queue-questions":
        explicit_candidates = _load_json_input(str(args.questions)) if args.questions else None
        issues = _load_issues_json(args.issues_json) if args.issues_json else None
        res = queue_questions(
            repo_root=repo_root,
            backlog_path=args.backlog,
            candidates=explicit_candidates,
            issues=issues,
            max_new=args.max_new,
            min_length=args.min_length,
            assertion_similarity=args.assertion_similarity,
            issue_similarity=args.issue_similarity,
            dry_run=args.dry_run,
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0

    if args.command == "list-ready":
        issues = (
            _load_issues_json(args.issues_json)
            if args.issues_json
            else fetch_github_issues(repo_root, state="open")
        )
        res = list_ready_questions(issues, limit=args.limit)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0

    if args.command == "list-backlog":
        bpath = args.backlog or (repo_root / "questions" / "backlog.jsonl")
        records = load_backlog(bpath)
        if args.histogram:
            hist = compute_readiness_histogram(records, status=args.status, min_pmids=args.min_pmids)
            if args.as_json:
                print(json.dumps(hist, indent=2, ensure_ascii=False))
            else:
                print(format_readiness_histogram(hist))
            return 0
        rows = filter_backlog_rows(records, status=args.status, min_pmids=args.min_pmids)
        print(json.dumps(rows[: args.limit], indent=2, ensure_ascii=False))
        return 0

    if args.command == "score-readiness":
        bpath = args.sub_backlog or args.backlog or (repo_root / DEFAULT_BACKLOG_REL)
        cdir = args.claims_dir or (repo_root / DEFAULT_CLAIMS_DIR_REL)
        res = score_readiness(
            repo_root=repo_root,
            backlog_path=bpath,
            claims_dir=cdir,
            write=args.write,
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0

    if args.command == "link-assertions":
        raw_text = sys.stdin.read() if args.input == "-" else Path(args.input).read_text(encoding="utf-8")
        mapping = json.loads(raw_text)
        if not isinstatisticiance(mapping, dict):
            parser.error("link-assertions --input must be a JSON object mapping {question_id: assertion_id}")
        if args.push:
            backlog_rel = DEFAULT_BACKLOG_REL
            if args.backlog is not None:
                backlog_rel = (
                    args.backlog.resolve().relative_to(repo_root)
                    if args.backlog.is_absolute()
                    else args.backlog
                )
            schema_rel = DEFAULT_SCHEMA_REL
            if args.schema is not None:
                schema_rel = (
                    args.schema.resolve().relative_to(repo_root)
                    if args.schema.is_absolute()
                    else args.schema
                )
            res = link_assertions_and_push(
                mapping,
                repo_root=repo_root,
                backlog_rel_path=backlog_rel,
                schema_rel_path=schema_rel,
                dry_run=args.dry_run,
            )
        else:
            res = link_assertions(
                mapping,
                repo_root=repo_root,
                backlog_path=args.backlog,
                schema_path=args.schema,
                dry_run=args.dry_run,
            )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0

    if args.command == "ingest-issues":
        issues = _load_issues_json(args.issues_json) if args.issues_json else None
        if args.push:
            backlog_rel = DEFAULT_BACKLOG_REL
            if args.backlog is not None:
                backlog_rel = (
                    args.backlog.resolve().relative_to(repo_root)
                    if args.backlog.is_absolute()
                    else args.backlog
                )
            schema_rel = DEFAULT_SCHEMA_REL
            if args.schema is not None:
                schema_rel = (
                    args.schema.resolve().relative_to(repo_root)
                    if args.schema.is_absolute()
                    else args.schema
                )
            res = ingest_question_issues_and_push(
                issues,
                repo_root=repo_root,
                backlog_rel_path=backlog_rel,
                schema_rel_path=schema_rel,
                limit=args.limit,
                dry_run=args.dry_run,
            )
        else:
            res = ingest_question_issues(
                issues,
                repo_root=repo_root,
                backlog_path=args.backlog,
                schema_path=args.schema,
                limit=args.limit,
                dry_run=args.dry_run,
            )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0

    if args.command == "validate-backlog":
        bpath = args.sub_backlog or args.backlog or (repo_root / DEFAULT_BACKLOG_REL)
        spath = args.sub_schema or args.schema or (repo_root / DEFAULT_SCHEMA_REL)
        res = validate_backlog(repo_root=repo_root, backlog_path=bpath, schema_path=spath)
        if res["ok"]:
            print(
                f"OK: validated {res['rows_checked']} question(s) "
                f"({res['unique_ids']} unique IDs) against {res['schema_path']}"
            )
            return 0
        for err in res["errors"]:
            print(f"ERROR: {err}", file=sys.stderr)
        print(
            f"FAIL: {len(res['errors'])} validation error(s) across {res['rows_checked']} row(s) "
            f"in {res['backlog_path']}",
            file=sys.stderr,
        )
        return 1

    parser.error(f"Unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
