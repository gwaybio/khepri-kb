#!/usr/bin/env python3
"""Assertion validation harness for Khepri-KB repositories.

Mechanically enforces:
  1. JSON Schema (assertions/schema.json) and governance contract (assertion_contract.yaml)
  2. Folder <-> status <-> software-assigned ID invariants
  3. Verdict & independent-study counting rules (no count inflation, no confidence_score)
  4. Cited claim provenance: every cited claim_id exists & is accepted at derivation.corpus_commit
  5. PMID anti-fabrication gate: every PMID mentioned in text must be carried by a cited claim
  6. Mandatory retrieval & adversarial counter-search gate: derivation.tools_run must include
     a primary ``search`` call yielding usable results (or >=2 distinct searches if empty) AND
     a distinct ``counter_search`` call.

Usage:
    uv run python scientific-governance/claim-validation-harness/assertion_validator.py [paths...]
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import jsonschema
import yaml

HARNESS_DIR = Path(__file__).resolve().parent
REPO_ROOT = HARNESS_DIR.parents[1]
DEFAULT_SCHEMA = REPO_ROOT / "assertions" / "schema.json"
DEFAULT_CONTRACT = REPO_ROOT / "scientific-governance" / "scientific-claim-rules" / "assertion_contract.yaml"
DEFAULT_ASSERTIONS_DIR = REPO_ROOT / "assertions"
DEFAULT_CLAIMS_DIR = REPO_ROOT / "claims" / "accepted"

PMID_MENTION_RE = re.compile(r"\bPMID[:\s]+(\d{5,9})\b", re.IGNORECASE)


@dataclass
class ValidationResult:
    path: Path
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return len(self.errors) == 0


def load_schema(schema_path: Path = DEFAULT_SCHEMA) -> dict:
    return json.loads(schema_path.read_text(encoding="utf-8"))


def load_contract(contract_path: Path = DEFAULT_CONTRACT) -> dict:
    return yaml.safe_load(contract_path.read_text(encoding="utf-8"))


def _normalize_pmid(raw: str | None) -> str:
    if not raw:
        return ""
    return re.sub(r"^PMID:\s*", "", str(raw).strip(), flags=re.IGNORECASE)


def _load_accepted_claim(
    claim_id: str,
    corpus_commit: str | None,
    claims_dir: Path,
    repo_root: Path,
) -> dict | None:
    """Resolve an accepted claim at corpus_commit (preferred) or local claims_dir."""
    if corpus_commit and re.fullmatch(r"[0-9a-f]{7,40}", corpus_commit):
        try:
            raw = subprocess.check_output(
                ["git", "show", f"{corpus_commit}:claims/accepted/{claim_id}.json"],
                cwd=repo_root,
                stderr=subprocess.DEVNULL,
            )
            data = json.loads(raw.decode("utf-8"))
            if isinstance(data, dict) and data.get("status") == "accepted":
                return data
        except Exception:
            pass

    local_path = claims_dir / f"{claim_id}.json"
    if local_path.is_file():
        try:
            data = json.loads(local_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("status") == "accepted":
                return data
        except Exception:
            return None
    return None


def _extract_mentioned_pmids(data: dict) -> set[str]:
    texts: list[str] = []
    for key in ("question", "statement", "scope", "still_open", "notes"):
        val = data.get(key)
        if isinstance(val, str):
            texts.append(val)
    for item in data.get("argument") or []:
        if isinstance(item, dict) and isinstance(item.get("contribution"), str):
            texts.append(item["contribution"])
    found: set[str] = set()
    for text in texts:
        for m in PMID_MENTION_RE.finditer(text):
            found.add(m.group(1))
    return found


def validate_assertion_dict(
    data: dict,
    *,
    file_path: Path | None = None,
    schema: dict | None = None,
    contract: dict | None = None,
    claims_dir: Path = DEFAULT_CLAIMS_DIR,
    repo_root: Path = REPO_ROOT,
    pmid_verifier: Callable[[str], bool] | None = None,
) -> ValidationResult:
    """Validate a single Assertion JSON dict against schema + governance rules."""
    result = ValidationResult(path=file_path or Path("<memory>"))
    schema = schema or load_schema()
    contract = contract or load_contract()

    if "confidence_score" in data:
        result.errors.append("Forbidden field 'confidence_score' present (Assertions carry categorical verdicts, not scores).")

    validator = jsonschema.Draft7Validator(schema)
    for err in sorted(validator.iter_errors(data), key=lambda e: list(e.path)):
        loc = ".".join(str(p) for p in err.path) or "<root>"
        result.errors.append(f"Schema error at {loc}: {err.message}")
    if result.errors:
        return result

    aid = data["assertion_id"]
    status = data["status"]
    verdict = data["verdict"]
    study_count = data["independent_study_count"]
    argument = data["argument"]
    derivation = data["derivation"]
    tools_run = derivation["tools_run"]
    claims_read = set(derivation["claims_read"])
    corpus_commit = derivation["corpus_commit"]

    id_patterns = contract["id_patterns"]
    if status == "pending":
        if not re.fullmatch(id_patterns["pending"], aid):
            result.errors.append(f"Pending assertion_id '{aid}' must match {id_patterns['pending']}.")
    elif status in ("accepted", "superseded"):
        if not re.fullmatch(id_patterns["accepted"], aid):
            result.errors.append(f"Accepted/superseded assertion_id '{aid}' must match {id_patterns['accepted']}.")
    elif status == "rejected":
        if not re.fullmatch(id_patterns["rejected"], aid):
            result.errors.append(f"Rejected assertion_id '{aid}' must match {id_patterns['rejected']}.")

    if status == "superseded" and not data.get("superseded_by"):
        result.errors.append("Status is 'superseded' but 'superseded_by' is missing.")

    if file_path is not None and file_path.suffix == ".json":
        if file_path.stem != aid:
            result.errors.append(f"Filename '{file_path.name}' does not match assertion_id '{aid}'.")
        folder = file_path.parent.name
        parent_folder = file_path.parent.parent.name if file_path.parent.parent else ""
        allowed_verdicts = set(contract["verdicts"].keys())
        require_verdict_subfolder = bool(
            contract.get("folder_layout", {}).get("require_accepted_verdict_subfolder", True)
        )
        if folder == "pending":
            if status != "pending":
                result.errors.append(f"File in assertions/pending/ must have status 'pending', got '{status}'.")
        elif folder == "accepted":
            if status not in ("accepted", "superseded"):
                result.errors.append(
                    f"File in assertions/accepted/ must have status 'accepted' or 'superseded', got '{status}'."
                )
            if require_verdict_subfolder:
                result.errors.append(
                    f"Accepted assertion '{aid}' must live in verdict subfolder "
                    f"'assertions/accepted/{verdict}/{aid}.json', not flat in 'assertions/accepted/'."
                )
        elif parent_folder == "accepted":
            if status not in ("accepted", "superseded"):
                result.errors.append(
                    f"File in assertions/accepted/{folder}/ must have status 'accepted' or 'superseded', got '{status}'."
                )
            if folder not in allowed_verdicts:
                result.errors.append(
                    f"Invalid verdict subfolder '{folder}' under assertions/accepted/; "
                    f"expected one of {sorted(allowed_verdicts)}."
                )
            elif folder != verdict:
                result.errors.append(
                    f"Assertion '{aid}' has verdict '{verdict}' but is placed in "
                    f"'assertions/accepted/{folder}/' (expected 'assertions/accepted/{verdict}/{aid}.json')."
                )
        elif folder == "rejected":
            if status != "rejected":
                result.errors.append(f"File in assertions/rejected/ must have status 'rejected', got '{status}'.")

    cited_ids: list[str] = []
    seen_cited: set[str] = set()
    roles_count = {"supports": 0, "challenges": 0, "qualifies": 0, "context": 0}
    for item in argument:
        cid = item["claim_id"]
        if cid in seen_cited:
            result.errors.append(f"Duplicate claim_id '{cid}' in argument.")
        seen_cited.add(cid)
        cited_ids.append(cid)
        roles_count[item["role"]] += 1
        if cid not in claims_read:
            result.errors.append(f"Cited claim '{cid}' in argument is missing from derivation.claims_read.")

    if verdict != "insufficient" and len(argument) == 0:
        result.errors.append(f"Verdict '{verdict}' requires at least one claim in argument.")

    resolved_claims: dict[str, dict] = {}
    carried_pmids: set[str] = set()
    cited_pmids: set[str] = set()
    for cid in sorted(claims_read | seen_cited):
        cdict = _load_accepted_claim(cid, corpus_commit, claims_dir, repo_root)
        if cdict is None:
            result.errors.append(
                f"Claim '{cid}' does not exist as an accepted claim at commit {corpus_commit} (or local {claims_dir})."
            )
            continue
        resolved_claims[cid] = cdict
        pmid = _normalize_pmid(cdict.get("source_pmid"))
        if pmid:
            carried_pmids.add(pmid)
            if cid in seen_cited:
                cited_pmids.add(pmid)

    vrule = contract["verdicts"][verdict]
    min_studies = int(vrule.get("min_independent_studies", 0))
    if study_count < min_studies:
        result.errors.append(
            f"Verdict '{verdict}' requires independent_study_count >= {min_studies}, got {study_count}."
        )
    min_sup = int(vrule.get("min_supports_claims", 0))
    if roles_count["supports"] < min_sup:
        result.errors.append(
            f"Verdict '{verdict}' requires >= {min_sup} 'supports' claim(s), got {roles_count['supports']}."
        )
    min_chal = int(vrule.get("min_challenges_claims", 0))
    if roles_count["challenges"] < min_chal:
        result.errors.append(
            f"Verdict '{verdict}' requires >= {min_chal} 'challenges' claim(s), got {roles_count['challenges']}."
        )
    if vrule.get("allow_unexplained_challenges") is False and roles_count["challenges"] > 0:
        result.errors.append(
            "Verdict 'established' cannot carry 'challenges' claims (use 'conflicting' or 'supported' with explicit limits)."
        )
    if vrule.get("requires_still_open") and len(data["still_open"].strip()) < 15:
        result.errors.append("Verdict 'insufficient' requires a substantive 'still_open' explanation (>= 15 chars).")

    if cited_ids and study_count > len(cited_ids):
        result.errors.append(
            f"independent_study_count ({study_count}) exceeds number of cited claims ({len(cited_ids)})."
        )
    if cited_pmids and study_count > len(cited_pmids):
        result.errors.append(
            f"independent_study_count ({study_count}) exceeds distinct source PMIDs cited ({len(cited_pmids)})."
        )

    mentioned_pmids = _extract_mentioned_pmids(data)
    for pmid in sorted(mentioned_pmids):
        if pmid in carried_pmids:
            continue
        if pmid_verifier is not None and pmid_verifier(pmid):
            continue
        result.errors.append(
            f"Unverified/possibly fabricated PMID:{pmid} is not carried by any cited or read accepted claim."
        )

    req_method = contract["retrieval_requirements"]["required_primary_method"]
    primary_calls = [t for t in tools_run if t["purpose"] == "primary"]
    counter_calls = [t for t in tools_run if t["purpose"] == "counter_search"]

    if not any(t["method"] == req_method for t in primary_calls):
        result.errors.append(
            f"derivation.tools_run must include at least one primary '{req_method}' call."
        )

    if contract["retrieval_requirements"].get("require_counter_search", True):
        if not counter_calls:
            result.errors.append(
                "derivation.tools_run must include at least one adversarial 'counter_search' call."
            )
        else:
            primary_sigs = {json.dumps(t["args"], sort_keys=True) for t in primary_calls}
            has_distinct_counter = any(
                json.dumps(t["args"], sort_keys=True) not in primary_sigs for t in counter_calls
            )
            if not has_distinct_counter:
                result.errors.append(
                    "Adversarial 'counter_search' call must use distinct args/query from primary search."
                )

    returned_union: set[str] = set()
    primary_returned: set[str] = set()
    for t in tools_run:
        ids = set(t.get("returned_claim_ids") or [])
        returned_union |= ids
        if t["purpose"] == "primary":
            primary_returned |= ids

    if verdict != "insufficient":
        if not primary_returned:
            result.errors.append(
                f"Primary search returned 0 usable claim IDs for non-insufficient verdict '{verdict}'."
            )
        elif cited_ids and not (seen_cited & returned_union):
            result.errors.append(
                "None of the cited claims in argument came from derivation.tools_run[*].returned_claim_ids."
            )
    else:
        if not returned_union:
            distinct_searches = {
                (t["method"], json.dumps(t["args"], sort_keys=True)) for t in tools_run
            }
            min_empty = int(contract["retrieval_requirements"].get("min_distinct_searches_if_empty", 2))
            if len(distinct_searches) < min_empty:
                result.errors.append(
                    f"Empty search results require >= {min_empty} distinct search attempts before declaring 'insufficient'."
                )

    return result


def validate_file(
    path: Path,
    *,
    schema: dict | None = None,
    contract: dict | None = None,
    claims_dir: Path = DEFAULT_CLAIMS_DIR,
    repo_root: Path = REPO_ROOT,
    pmid_verifier: Callable[[str], bool] | None = None,
) -> ValidationResult:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        return ValidationResult(path=path, errors=[f"Invalid JSON: {exc}"])
    if not isinstance(data, dict):
        return ValidationResult(path=path, errors=["Top-level JSON value must be an object."])
    return validate_assertion_dict(
        data,
        file_path=path,
        schema=schema,
        contract=contract,
        claims_dir=claims_dir,
        repo_root=repo_root,
        pmid_verifier=pmid_verifier,
    )


def discover_assertion_files(paths: list[Path], assertions_dir: Path = DEFAULT_ASSERTIONS_DIR) -> list[Path]:
    if not paths:
        found: list[Path] = []
        for sub in ("pending", "accepted", "rejected"):
            d = assertions_dir / sub
            if d.is_dir():
                if sub == "accepted":
                    found.extend(sorted(p for p in d.rglob("*.json") if p.is_file()))
                else:
                    found.extend(sorted(d.glob("*.json")))
        return found
    found = []
    for p in paths:
        if p.is_dir():
            found.extend(sorted(f for f in p.rglob("*.json") if f.is_file() and f.name != "schema.json"))
        elif p.is_file() and p.suffix == ".json" and p.name != "schema.json":
            found.append(p)
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate Assertion JSON records.")
    parser.add_argument("paths", nargs="*", type=Path, help="Assertion JSON files or directories.")
    parser.add_argument("--schema", type=Path, default=DEFAULT_SCHEMA)
    parser.add_argument("--contract", type=Path, default=DEFAULT_CONTRACT)
    parser.add_argument("--claims-dir", type=Path, default=DEFAULT_CLAIMS_DIR)
    args = parser.parse_args(argv)

    schema = load_schema(args.schema)
    contract = load_contract(args.contract)
    files = discover_assertion_files(args.paths)

    if not files:
        print("assertion_validator: 0 assertion files to validate (schema + contract OK)")
        return 0

    passed = 0
    failed = 0
    for fpath in files:
        res = validate_file(
            fpath,
            schema=schema,
            contract=contract,
            claims_dir=args.claims_dir,
        )
        if res.ok:
            passed += 1
        else:
            failed += 1
            print(f"FAIL {fpath}:")
            for e in res.errors:
                print(f"  - {e}")

    print(f"assertion_validator: {passed} passed, {failed} failed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
