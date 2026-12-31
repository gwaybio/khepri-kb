"""Deterministic queue, deduplication, and serialized worktree-push engine for Khepri-KB.

Reads agent names, handles, tags, project slug, and PI co-author trailer dynamically
from `khepri.yaml`, supporting parallel workflow waves with zero collisions via a
shared `<git-common-dir>/<slug>-push.lock` file lock.
"""
from __future__ import annotations

import fcntl
import io
import json
import os
import re
import subprocess
import tarfile
import tempfile
import time
import uuid
from datetime import date, datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Callable

from khepri.config import KhepriConfig
from khepri.core.lookups import normalize_pmid, verify_pmid

DEFAULT_RUN_LOG_REL = Path("logs") / "claim_pipeline_runs_log.jsonl"
DEFAULT_REMOTE = "origin"
DEFAULT_TARGET_BRANCH = "main"
DEFAULT_FETCH_TIMEOUT_SECONDS = 30
_REMOTE_CLAIM_PATHS = ("claims/pending", "claims/secondary", "claims/accepted", "claims/rejected")
_REMOTE_DEDUP_PATHS = (*_REMOTE_CLAIM_PATHS, "literature/processed.md", "literature/queue.md")

PMID_RE = re.compile(r"\bPMID[:\s]+(\d{5,9})\b", re.IGNORECASE)
HEADER_PMID_RE = re.compile(r"###\s+PMID\s*\n+\s*(?:PMID:)?(\d{5,9})\b", re.IGNORECASE)
PLAIN_PMID_RE = re.compile(r"^(\d{5,9})$")
LOCAL_PDF_PMID_RE = re.compile(r"^PMID(\d{5,9})(?:[_\-. ]|$)", re.IGNORECASE)


def collect_local_pdfs(repo_root: Path) -> dict[str, Path]:
    pdf_dir = repo_root / "literature" / "paywalled_pdfs"
    if not pdf_dir.is_dir():
        return {}
    found: dict[str, Path] = {}
    for p in sorted(pdf_dir.glob("*.pdf")):
        m = LOCAL_PDF_PMID_RE.match(p.stem)
        if not m:
            continue
        pmid = m.group(1)
        is_dup = p.stem.lower().endswith("_dup")
        if pmid not in found or (not is_dup and found[pmid].stem.lower().endswith("_dup")):
            found[pmid] = p.resolve()
    return found


def extract_pmid_from_issue(issue: dict[str, Any]) -> str | None:
    title = issue.get("title") or ""
    body = issue.get("body") or ""
    for pattern, text in ((PMID_RE, title), (HEADER_PMID_RE, body), (PMID_RE, body)):
        m = pattern.search(text)
        if m:
            return m.group(1)
    return None


def _extract_source_pmid_from_json_bytes(raw: bytes) -> str | None:
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    pmid = normalize_pmid(data.get("source_pmid"))
    return pmid if pmid.isdigit() else None


def _is_git_repo_root(repo_root: Path) -> bool:
    if not repo_root.is_dir():
        return False
    try:
        res = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
            stdin=subprocess.DEVNULL,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    if res.returncode != 0 or not res.stdout.strip():
        return False
    try:
        return Path(res.stdout.strip()).resolve() == repo_root.resolve()
    except OSError:
        return False


def _best_effort_fetch_ref(
    repo_root: Path,
    remote: str = DEFAULT_REMOTE,
    branch: str = DEFAULT_TARGET_BRANCH,
    timeout: int = DEFAULT_FETCH_TIMEOUT_SECONDS,
) -> bool:
    if not _is_git_repo_root(repo_root):
        return False
    try:
        has_remote = subprocess.run(
            ["git", "remote", "get-url", remote],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
            stdin=subprocess.DEVNULL,
            timeout=10,
        )
        if has_remote.returncode != 0:
            return False
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
        res = subprocess.run(
            ["git", "fetch", remote, branch, "--quiet"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
            stdin=subprocess.DEVNULL,
            env=env,
            timeout=timeout,
        )
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def collect_markdown_pmids_from_text(text: str) -> set[str]:
    pmids: set[str] = set()
    for m in PMID_RE.finditer(text):
        pmids.add(m.group(1))
    for line in text.splitlines():
        if line.strip().startswith("|"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) >= 2:
                candidate = normalize_pmid(cells[1])
                if PLAIN_PMID_RE.match(candidate):
                    pmids.add(candidate)
    return pmids


def collect_markdown_pmids(path: Path) -> set[str]:
    if not path.is_file():
        return set()
    return collect_markdown_pmids_from_text(path.read_text(encoding="utf-8"))


def _collect_git_ref_state(
    repo_root: Path,
    ref: str = f"{DEFAULT_REMOTE}/{DEFAULT_TARGET_BRANCH}",
    paths: tuple[str, ...] = _REMOTE_DEDUP_PATHS,
) -> tuple[dict[str, set[str]], set[str], set[str]]:
    claim_map: dict[str, set[str]] = {}
    processed_set: set[str] = set()
    queue_set: set[str] = set()
    if not _is_git_repo_root(repo_root):
        return claim_map, processed_set, queue_set
    try:
        verify = subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
            stdin=subprocess.DEVNULL,
            timeout=10,
        )
        if verify.returncode != 0:
            return claim_map, processed_set, queue_set
        ls_res = subprocess.run(
            ["git", "ls-tree", "--name-only", ref, "--", *paths],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
            stdin=subprocess.DEVNULL,
            timeout=30,
        )
        existing = [ln.strip() for ln in ls_res.stdout.splitlines() if ln.strip()]
        if ls_res.returncode != 0 or not existing:
            return claim_map, processed_set, queue_set
        arch = subprocess.run(
            ["git", "archive", "--format=tar", ref, "--", *existing],
            cwd=repo_root,
            capture_output=True,
            check=False,
            stdin=subprocess.DEVNULL,
            timeout=60,
        )
        if arch.returncode != 0 or not arch.stdout:
            return claim_map, processed_set, queue_set
    except (OSError, subprocess.SubprocessError):
        return claim_map, processed_set, queue_set

    try:
        with tarfile.open(fileobj=io.BytesIO(arch.stdout), mode="r:") as tf:
            for member in tf.getmembers():
                if not member.isfile():
                    continue
                rel = PurePosixPath(member.name)
                parts = rel.parts
                extracted = tf.extractfile(member)
                if extracted is None:
                    continue
                raw = extracted.read()
                if (
                    len(parts) == 3
                    and parts[0] == "claims"
                    and parts[1] in ("pending", "secondary", "accepted", "rejected")
                    and rel.suffix == ".json"
                ):
                    pmid = _extract_source_pmid_from_json_bytes(raw)
                    if pmid:
                        claim_map.setdefault(pmid, set()).add(rel.as_posix())
                elif rel.as_posix() == "literature/processed.md":
                    processed_set.update(
                        collect_markdown_pmids_from_text(raw.decode("utf-8", errors="replace"))
                    )
                elif rel.as_posix() == "literature/queue.md":
                    queue_set.update(
                        collect_markdown_pmids_from_text(raw.decode("utf-8", errors="replace"))
                    )
    except tarfile.TarError:
        return claim_map, processed_set, queue_set

    return claim_map, processed_set, queue_set


def _collect_local_claim_source_pmids(repo_root: Path) -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for folder in ("pending", "secondary", "accepted", "rejected"):
        d = repo_root / "claims" / folder
        if not d.is_dir():
            continue
        for p in sorted(d.glob("*.json")):
            try:
                raw = p.read_bytes()
            except OSError:
                continue
            pmid = _extract_source_pmid_from_json_bytes(raw)
            if pmid:
                found.setdefault(pmid, set()).add(p.relative_to(repo_root).as_posix())
    return found


def _collect_repo_pmid_state(
    repo_root: Path,
    *,
    fetch: bool = True,
    remote: str = DEFAULT_REMOTE,
    target_branch: str = DEFAULT_TARGET_BRANCH,
) -> tuple[dict[str, list[str]], set[str], set[str]]:
    if fetch:
        _best_effort_fetch_ref(repo_root, remote=remote, branch=target_branch)
    remote_claims, remote_processed, remote_queue = _collect_git_ref_state(
        repo_root, ref=f"{remote}/{target_branch}"
    )
    local_claims = _collect_local_claim_source_pmids(repo_root)
    local_processed = collect_markdown_pmids(repo_root / "literature" / "processed.md")
    local_queue = collect_markdown_pmids(repo_root / "literature" / "queue.md")

    merged: dict[str, set[str]] = {p: set(paths) for p, paths in remote_claims.items()}
    for p, paths in local_claims.items():
        merged.setdefault(p, set()).update(paths)
    return (
        {p: sorted(paths) for p, paths in merged.items()},
        remote_processed | local_processed,
        remote_queue | local_queue,
    )


def fetch_github_issues(
    repo_root: Path,
    *,
    state: str = "all",
    label: str | None = None,
    limit: int = 10000,
    issues_json: Path | None = None,
) -> list[dict[str, Any]]:
    if issues_json is not None:
        return json.loads(issues_json.read_text(encoding="utf-8"))
    cmd = [
        "gh", "issue", "list",
        "--state", state,
        "--limit", str(limit),
        "--json", "number,title,state,labels,body,url",
    ]
    if label:
        cmd.extend(["--label", label])
    res = subprocess.run(cmd, cwd=repo_root, capture_output=True, text=True, check=True)
    return json.loads(res.stdout)


def collect_issue_pmids(issues: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    by_pmid: dict[str, list[dict[str, Any]]] = {}
    for iss in issues:
        blob = f"{iss.get('title') or ''}\n{iss.get('body') or ''}"
        seen: set[str] = set()
        for pat in (HEADER_PMID_RE, PMID_RE):
            for m in pat.finditer(blob):
                seen.add(m.group(1))
        for pmid in seen:
            by_pmid.setdefault(pmid, []).append(
                {
                    "number": iss["number"],
                    "state": iss.get("state", ""),
                    "title": iss.get("title", ""),
                }
            )
    return by_pmid


def dedup_pmids(
    pmids: list[str],
    repo_root: Path,
    issues: list[dict[str, Any]] | None = None,
    *,
    fetch: bool = True,
) -> dict[str, Any]:
    norm_pmids: list[str] = []
    seen_input: set[str] = set()
    for raw in pmids:
        p = normalize_pmid(raw)
        if p and p not in seen_input:
            seen_input.add(p)
            norm_pmids.append(p)

    claim_map, processed_set, queue_set = _collect_repo_pmid_state(repo_root, fetch=fetch)
    issue_map = collect_issue_pmids(issues) if issues is not None else {}

    new_pmids: list[str] = []
    duplicates: list[dict[str, Any]] = []
    for pmid in norm_pmids:
        reasons: list[str] = []
        if pmid in claim_map:
            reasons.append(f"in_claims:{len(claim_map[pmid])}")
        if pmid in processed_set:
            reasons.append("in_processed_md")
        if pmid in queue_set:
            reasons.append("in_queue_md")
        if pmid in issue_map:
            nums = ",".join(f"#{i['number']}({i['state']})" for i in issue_map[pmid])
            reasons.append(f"in_github_issue:{nums}")
        if reasons:
            duplicates.append({"pmid": pmid, "reasons": reasons})
        else:
            new_pmids.append(pmid)

    return {"checked": len(norm_pmids), "new": new_pmids, "duplicates": duplicates}


def _issue_is_oa_ready(issue: dict[str, Any]) -> bool:
    labels = {
        lbl["name"].lower() if isinstance(lbl, dict) else str(lbl).lower()
        for lbl in issue.get("labels", [])
    }
    if "ready" in labels:
        return True
    title = (issue.get("title") or "").upper()
    body = (issue.get("body") or "").upper()
    if (
        "PAYWALL" in title
        or "PUBLISHER-OA" in title
        or "FULL TEXT STATUS: NOT READY" in body
        or "**FULL TEXT STATUS:** NOT READY" in body
    ):
        return False
    return (
        "PMC" in body
        or "UNPAYWALL PDF:" in body
        or "— OA" in title
        or "- OA" in title
        or "FULL TEXT STATUS: READY" in body
        or "**FULL TEXT STATUS:** READY" in body
    )


def _issue_paper_type(issue: dict[str, Any]) -> str:
    labels = {
        lbl["name"].lower() if isinstance(lbl, dict) else str(lbl).lower()
        for lbl in issue.get("labels", [])
    }
    body = (issue.get("body") or "").lower()
    if "review" in labels or "review / guideline" in body or "paper type: review" in body:
        return "review"
    return "primary"


def list_ready_issues(
    repo_root: Path,
    cfg: KhepriConfig,
    issues: list[dict[str, Any]],
    *,
    limit: int = 20,
    oa_only: bool = True,
    include_reviews: bool = True,
    only_issues: set[int] | None = None,
    fetch: bool = True,
) -> list[dict[str, Any]]:
    """Filter open extractor paper issues to unprocessed, ready candidates."""
    claim_map, processed_set, _ = _collect_repo_pmid_state(repo_root, fetch=fetch)
    local_pdfs = collect_local_pdfs(repo_root)
    prefix = f"[{cfg.agent('extractor').tag}]".upper()

    ready: list[dict[str, Any]] = []
    for iss in sorted(issues, key=lambda x: int(x["number"])):
        if (iss.get("state") or "OPEN").upper() != "OPEN":
            continue
        num = int(iss["number"])
        if only_issues and num not in only_issues:
            continue
        title = iss.get("title") or ""
        if not title.upper().startswith(prefix):
            continue
        pmid = extract_pmid_from_issue(iss)
        if not pmid or pmid in claim_map or pmid in processed_set:
            continue
        paper_type = _issue_paper_type(iss)
        if not include_reviews and paper_type == "review":
            continue
        local_pdf = local_pdfs.get(pmid)
        oa_ready = _issue_is_oa_ready(iss) or (local_pdf is not None)
        if oa_only and not oa_ready:
            continue
        ready.append(
            {
                "issue_number": num,
                "pmid": pmid,
                "title": title,
                "paper_type": paper_type,
                "oa_ready": oa_ready,
                "local_pdf": str(local_pdf) if local_pdf is not None else None,
                "url": iss.get("url", ""),
            }
        )
        if len(ready) >= limit:
            break
    return ready


def format_extractor_issue(
    meta: dict[str, Any],
    cfg: KhepriConfig,
    source_issue: int | None = None,
) -> tuple[str, str, str]:
    """Return (issue_title, issue_body, access_tag) parameterized by `khepri.yaml`."""
    ext = cfg.agent("extractor")
    gnd = cfg.agent("grounder")
    orch = cfg.agent("orchestrator")

    pmid = normalize_pmid(meta["pmid"])
    title = (meta.get("title") or "").rstrip(".")
    journal = meta.get("journal") or "Unknown journal"
    year = meta.get("year") or "n.d."
    doi = meta.get("doi") or "none"
    pmcid = meta.get("pmcid")
    authors_list = meta.get("authors") or []
    authors = ", ".join(authors_list) + (" et al." if len(authors_list) >= 3 else "")
    if not authors:
        authors = "Unknown authors"

    unpaywall_pdf_url = meta.get("unpaywall_pdf_url")
    if pmcid:
        access_tag = "OA"
        ft_status = (
            f"READY — PMC full text confirmed ({pmcid}, "
            f"https://www.ncbi.nlm.nih.gov/pmc/articles/{pmcid}/)"
        )
        source = "PubMed / PMC"
    elif unpaywall_pdf_url:
        access_tag = "OA"
        ft_status = f"READY — Unpaywall OA PDF verified (Unpaywall PDF: {unpaywall_pdf_url})"
        source = "Unpaywall OA PDF"
    else:
        access_tag = "PAYWALLED"
        ft_status = (
            f"NOT READY — Not in PMC (paywalled or publisher-hosted). "
            f"{ext.name} waits for the `ready` label or PDF in `literature/paywalled_pdfs/`."
        )
        source = "PDF upload"

    provenance = (
        f"Auto-queued from cited primary literature in issue #{source_issue}."
        if source_issue is not None
        else f"Seeded via `khepri seed` for {cfg.disease.short_name}."
    )
    issue_title = f"[{ext.tag}] Read: {authors} ({year}) — {journal} — PMID:{pmid} — {access_tag}"
    body = f"""### Paper title

{title}

### PMID

{pmid}

### DOI

{doi}

### Source

{source}

### Paper type

Primary research: extract claims

### Priority

Normal: standard queue

### Focus (optional)

{provenance}

**Full text status:** {ft_status}

### Directed by

{orch.name}

### {ext.name} checklist

- [ ] Check `literature/processed.md` — paper not already read
- [ ] Fetch full text (PMC preferred) or wait for `ready` label / PDF if paywalled
- [ ] PRIMARY ONLY: extract all relevant {cfg.disease.short_name} claims, each with a verbatim `source_quote`
- [ ] PRIMARY ONLY: assign `evidence_strength` per `scientific-governance/scientific-claim-rules/evidence_rubric.yaml`
- [ ] PRIMARY ONLY: reserve ID via `khepri ids pending`, save as `claims/pending/pending_<hex>.json`, `semantic_triple` null ({gnd.name} grounds)
- [ ] Run `uv run khepri validate` — all PASS
- [ ] Commit with message: `claim({ext.handle}): short title`
- [ ] Update `literature/processed.md` with paper + claim IDs
- [ ] Comment on this issue (`[{ext.name}] STATUS:`) with claim IDs extracted
"""
    return issue_title, body, access_tag


def _user_agent(cfg: KhepriConfig) -> str:
    from khepri.core.fetcher import make_user_agent

    return make_user_agent(cfg.project.slug, cfg.project.pi_email)


def default_unpaywall_verified_pdf(doi: str, cfg: KhepriConfig) -> str | None:
    """Resolve a DOI via Unpaywall and return the PDF URL only if it serves `%PDF-` bytes."""
    from khepri.core.fetcher import lookup_unpaywall_pdf_url, verify_pdf_url

    ua = _user_agent(cfg)
    pdf_url = lookup_unpaywall_pdf_url(doi, email=cfg.project.pi_email, user_agent=ua)
    if pdf_url and verify_pdf_url(pdf_url, user_agent=ua):
        return pdf_url
    return None


def queue_cited_pmids(
    pmids: list[str],
    repo_root: Path,
    cfg: KhepriConfig,
    *,
    source_issue: int | None = None,
    max_new: int = 25,
    oa_only: bool = False,
    require_in_scope: bool = False,
    dry_run: bool = False,
    issues: list[dict[str, Any]] | None = None,
    verifier: Callable[[str], dict[str, Any]] | None = None,
    unpaywall_resolver: Callable[[str], str | None] | None = None,
    sleep_seconds: float = 0.4,
    fetch: bool = True,
) -> dict[str, Any]:
    """Deduplicate, PubMed-verify, Unpaywall-check, and open extractor issues for candidate PMIDs.

    PMIDs without a PMC copy but with a DOI are checked against Unpaywall; a verified `%PDF-`
    URL promotes the issue to OA (and lets it through `oa_only`).
    """
    dedup = dedup_pmids(pmids, repo_root=repo_root, issues=issues, fetch=fetch)
    if verifier is None:
        verifier = lambda p: verify_pmid(p, tool=cfg.project.slug, email=cfg.project.pi_email)
    if unpaywall_resolver is None:
        unpaywall_resolver = lambda doi: default_unpaywall_verified_pdf(doi, cfg)

    ext = cfg.agent("extractor")
    created: list[dict[str, Any]] = []
    skipped_errors: list[dict[str, Any]] = []
    skipped_non_oa: list[str] = []
    skipped_out_of_scope: list[dict[str, str]] = []
    scope_vocab = None
    if require_in_scope and (cfg.disease.scope_drift.core_mesh or cfg.disease.scope_drift.core_keywords):
        from khepri.core.scope_drift import ScopeVocabulary

        scope_vocab = ScopeVocabulary.from_scope_config(cfg.disease.scope_drift)

    for pmid in dedup["new"]:
        if len(created) >= max_new:
            break
        meta = verifier(pmid)
        if sleep_seconds > 0:
            time.sleep(sleep_seconds)
        if not meta or meta.get("error"):
            skipped_errors.append(
                {"pmid": pmid, "error": (meta or {}).get("error", "lookup failed")}
            )
            continue
        if not meta.get("pmcid") and meta.get("doi"):
            try:
                upw_url = unpaywall_resolver(meta["doi"])
            except Exception:
                upw_url = None
            if upw_url:
                meta = {**meta, "unpaywall_pdf_url": upw_url}
        if oa_only and not (meta.get("pmcid") or meta.get("unpaywall_pdf_url")):
            skipped_non_oa.append(pmid)
            continue
        if scope_vocab is not None:
            from khepri.core.scope_drift import PaperMeta, classify_paper

            pm = PaperMeta(
                pmid=pmid,
                title=str(meta.get("title") or ""),
                abstract=str(meta.get("abstract") or ""),
                mesh_descriptors=tuple(meta.get("mesh_descriptors") or ()),
                keywords=tuple(meta.get("keywords") or ()),
            )
            cat, reason = classify_paper(pm, scope_vocab)
            if cat == "flagged_drift":
                skipped_out_of_scope.append({"pmid": pmid, "reason": reason})
                continue

        issue_title, body, access_tag = format_extractor_issue(
            meta, cfg=cfg, source_issue=source_issue
        )
        if dry_run:
            created.append(
                {"pmid": pmid, "access": access_tag, "title": issue_title, "dry_run": True}
            )
            continue

        with tempfile.NamedTemporaryFile("w", suffix=".md", encoding="utf-8", delete=False) as tf:
            tf.write(body)
            tf_path = tf.name
        try:
            res = subprocess.run(
                [
                    "gh", "issue", "create",
                    "--title", issue_title,
                    "--label", f"paper,{ext.handle},pending",
                    "--body-file", tf_path,
                ],
                cwd=repo_root,
                capture_output=True,
                text=True,
                check=False,
            )
            lines = [ln.strip() for ln in (res.stdout or "").splitlines() if ln.strip()]
            if res.returncode != 0 or not lines:
                err_msg = (res.stderr or res.stdout or "").strip() or f"gh issue create exited {res.returncode} with empty stdout"
                skipped_errors.append({"pmid": pmid, "error": err_msg})
                if "secondary rate limit" in err_msg.lower() or "rate limit" in err_msg.lower():
                    break
                continue
            url = lines[-1]
            created.append({"pmid": pmid, "access": access_tag, "title": issue_title, "url": url})
        finally:
            Path(tf_path).unlink(missing_ok=True)
        if sleep_seconds > 0:
            time.sleep(sleep_seconds)

    return {
        "checked": dedup["checked"],
        "duplicates": dedup["duplicates"],
        "created": created,
        "skipped_non_oa": skipped_non_oa,
        "skipped_out_of_scope": skipped_out_of_scope,
        "skipped_errors": skipped_errors,
    }


_ISSUE_DOI_RE = re.compile(r"\b(10\.\d{4,9}/[^\s<>\"')]+)", re.IGNORECASE)
ESUMMARY_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi"


def extract_doi_from_issue(issue: dict[str, Any]) -> str | None:
    """Return the first DOI found in an extractor issue body, if any."""
    m = _ISSUE_DOI_RE.search(issue.get("body") or "")
    return m.group(1).rstrip(".,;:") if m else None


def fetch_dois_for_pmids(pmids: list[str], cfg: KhepriConfig, *, timeout: float = 20) -> dict[str, str]:
    """Batch-resolve DOIs for bare PMIDs via PubMed esummary (best effort; failures are skipped)."""
    import requests

    out: dict[str, str] = {}
    for start in range(0, len(pmids), 200):
        batch = pmids[start : start + 200]
        try:
            resp = requests.post(
                ESUMMARY_URL,
                data={
                    "db": "pubmed",
                    "id": ",".join(batch),
                    "retmode": "json",
                    "email": cfg.project.pi_email,
                    "tool": cfg.project.slug,
                },
                headers={"User-Agent": _user_agent(cfg)},
                timeout=timeout,
            )
            if resp.status_code != 200:
                continue
            result = resp.json().get("result") or {}
        except Exception:
            continue
        for pid in batch:
            rec = result.get(pid)
            if not isinstance(rec, dict):
                continue
            for aid in rec.get("articleids") or []:
                if isinstance(aid, dict) and aid.get("idtype") == "doi" and aid.get("value"):
                    out[pid] = str(aid["value"]).strip()
                    break
    return out


def promote_title_to_oa(title: str) -> str:
    """Rewrite an issue title's trailing PAYWALLED/PUBLISHER-OA tag (or missing tag) to `— OA`."""
    cleaned = re.sub(
        r"\s*[—–-]\s*(?:PAYWALLED|PAYWALL|PUBLISHER-OA|PDF-BLOCKED)\s*$",
        "",
        title.strip(),
        flags=re.IGNORECASE,
    )
    if re.search(r"[—–-]\s*OA\s*$", cleaned, flags=re.IGNORECASE):
        return cleaned
    return f"{cleaned} — OA"


def rescue_paywalled_issues(
    repo_root: Path,
    cfg: KhepriConfig,
    issues: list[dict[str, Any]],
    *,
    limit: int = 100,
    apply: bool = False,
    pace_seconds: float = 1.5,
    unpaywall_lookup: Callable[[str], str | None] | None = None,
    pdf_verifier: Callable[[str], bool] | None = None,
    doi_fetcher: Callable[[list[str]], dict[str, str]] | None = None,
    fetch: bool = True,
) -> dict[str, Any]:
    """Scan open non-OA extractor issues and promote those with a verified Unpaywall PDF to OA.

    Dry run by default. With ``apply=True`` each rescued issue is renamed to `— OA`, gets the
    `ready` label, and receives a STATUS comment carrying the `Unpaywall PDF:` URL.
    """
    from khepri.core.fetcher import lookup_unpaywall_pdf_url, verify_pdf_url

    ua = _user_agent(cfg)
    if unpaywall_lookup is None:
        unpaywall_lookup = lambda doi: lookup_unpaywall_pdf_url(
            doi, email=cfg.project.pi_email, user_agent=ua
        )
    if pdf_verifier is None:
        pdf_verifier = lambda url: verify_pdf_url(url, user_agent=ua)
    if doi_fetcher is None:
        doi_fetcher = lambda pmids: fetch_dois_for_pmids(pmids, cfg)

    claim_map, processed_set, _ = _collect_repo_pmid_state(repo_root, fetch=fetch)
    prefix = f"[{cfg.agent('extractor').tag}]".upper()

    candidates: list[tuple[dict[str, Any], str, str | None]] = []
    for iss in sorted(issues, key=lambda x: int(x["number"])):
        if (iss.get("state") or "OPEN").upper() != "OPEN":
            continue
        if not (iss.get("title") or "").upper().startswith(prefix):
            continue
        if _issue_is_oa_ready(iss):
            continue
        pmid = extract_pmid_from_issue(iss)
        if not pmid or pmid in claim_map or pmid in processed_set:
            continue
        candidates.append((iss, pmid, extract_doi_from_issue(iss)))
        if len(candidates) >= limit:
            break

    missing = [pmid for _iss, pmid, doi in candidates if not doi]
    fetched = doi_fetcher(missing) if missing else {}

    orch = cfg.agent("orchestrator")
    ext = cfg.agent("extractor")
    rescued: list[dict[str, Any]] = []
    skipped_no_doi = skipped_not_oa = skipped_non_pdf = 0
    for iss, pmid, doi in candidates:
        resolved = doi or fetched.get(pmid)
        if not resolved:
            skipped_no_doi += 1
            continue
        pdf_url = unpaywall_lookup(resolved)
        if not pdf_url:
            skipped_not_oa += 1
            continue
        if not pdf_verifier(pdf_url):
            skipped_non_pdf += 1
            continue
        num = int(iss["number"])
        entry = {
            "issue_number": num,
            "pmid": pmid,
            "doi": resolved,
            "unpaywall_pdf_url": pdf_url,
            "new_title": promote_title_to_oa(iss.get("title") or ""),
            "applied": False,
        }
        if apply:
            subprocess.run(
                ["gh", "issue", "edit", str(num), "--title", entry["new_title"], "--add-label", "ready"],
                cwd=repo_root, capture_output=True, text=True, check=True,
            )
            comment = (
                f"[{orch.name}] STATUS: Verified Open Access PDF via Unpaywall (`%PDF-` confirmed).\n\n"
                f"Unpaywall PDF: {pdf_url}\n\n"
                f"Promoted issue to `OA` and added `ready` label for {ext.name}."
            )
            subprocess.run(
                ["gh", "issue", "comment", str(num), "--body", comment],
                cwd=repo_root, capture_output=True, text=True, check=True,
            )
            entry["applied"] = True
            if pace_seconds > 0:
                time.sleep(pace_seconds)
        rescued.append(entry)

    return {
        "scanned": len(candidates),
        "checked_with_doi": len(candidates) - skipped_no_doi,
        "rescued_count": len(rescued),
        "rescued": rescued,
        "skipped_no_doi": skipped_no_doi,
        "skipped_not_oa": skipped_not_oa,
        "skipped_non_pdf": skipped_non_pdf,
        "dry_run": not apply,
    }


def record_processed(
    processed_path: Path,
    paper: str,
    pmid: str,
    claim_count: int,
    claim_ids: list[str],
    processed_date: str | None = None,
) -> dict[str, Any]:
    """Idempotently append a paper row to `literature/processed.md`."""
    pmid_clean = normalize_pmid(pmid)
    if pmid_clean in collect_markdown_pmids(processed_path):
        return {"updated": False, "reason": "already_present", "pmid": pmid_clean}

    d = processed_date or date.today().isoformat()
    ids_text = ", ".join(claim_ids) if claim_ids else "0 claims"
    row = f"| {paper} | {pmid_clean} | {claim_count} | {d} | {ids_text} |\n"
    existing = (
        processed_path.read_text(encoding="utf-8")
        if processed_path.is_file()
        else (
            "# Processed Literature\n\n"
            "| Paper | PMID | Claims extracted | Date processed | Claim IDs |\n"
            "|-------|------|-----------------|----------------|-----------|\n"
        )
    )
    if existing and not existing.endswith("\n"):
        existing += "\n"
    processed_path.write_text(existing + row, encoding="utf-8")
    return {"updated": True, "pmid": pmid_clean, "row": row.strip()}


def _git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=check)


def push_worktree(
    worktree: Path,
    *,
    slug: str = "khepri-kb",
    remote: str = "origin",
    target_branch: str = "main",
    max_retries: int = 5,
    remove: bool = False,
    record_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Serialize fetch -> rebase origin/main -> push HEAD:main across concurrent worktrees."""
    wt = worktree.resolve()
    common_dir = Path(
        _git(wt, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip()
    )
    main_checkout = common_dir.parent
    branch = _git(wt, "branch", "--show-current").stdout.strip()
    if not branch or branch == target_branch:
        raise RuntimeError(f"Refusing to run push-worktree on branch {branch!r} in {wt}")

    lock_path = common_dir / f"{slug}-push.lock"
    with lock_path.open("w", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        last_err = ""
        pushed_sha = ""
        for attempt in range(1, max_retries + 1):
            _git(wt, "fetch", remote, target_branch)
            rebase = _git(wt, "rebase", f"{remote}/{target_branch}", check=False)
            if rebase.returncode != 0:
                _git(wt, "rebase", "--abort", check=False)
                raise RuntimeError(
                    f"Rebase conflict on {wt} (attempt {attempt}): {rebase.stderr.strip()}"
                )
            if record_meta is not None:
                rec = record_processed(
                    processed_path=wt / "literature" / "processed.md",
                    paper=record_meta["paper"],
                    pmid=record_meta["pmid"],
                    claim_count=record_meta["claim_count"],
                    claim_ids=record_meta.get("claim_ids", []),
                    processed_date=record_meta.get("processed_date"),
                )
                if rec.get("updated"):
                    _git(wt, "add", "literature/processed.md")
                    _git(wt, "commit", "--amend", "--no-edit")
            push = _git(wt, "push", remote, f"HEAD:refs/heads/{target_branch}", check=False)
            if push.returncode == 0:
                pushed_sha = _git(wt, "rev-parse", "HEAD").stdout.strip()
                break
            last_err = (push.stderr or push.stdout).strip()
            if "ERROR: this push would update main" in last_err or "pre-push" in last_err.lower():
                raise RuntimeError(f"Pre-push hook refused push from {wt}: {last_err}")
            time.sleep(min(2.0 * attempt, 5.0))
        else:
            raise RuntimeError(f"Failed to push {wt} after {max_retries} attempts: {last_err}")

        removed = False
        if remove:
            _git(wt, "fetch", remote, target_branch)
            _git(main_checkout, "worktree", "remove", str(wt))
            anc = _git(
                main_checkout, "merge-base", "--is-ancestor", branch, f"{remote}/{target_branch}", check=False
            )
            if anc.returncode != 0:
                raise RuntimeError(
                    f"Refusing to delete {branch}: not an ancestor of {remote}/{target_branch}"
                )
            _git(main_checkout, "branch", "-D", branch)
            removed = True

    return {
        "pushed_sha": pushed_sha,
        "branch": branch,
        "target_branch": target_branch,
        "removed": removed,
    }


def append_run_log(log_path: Path, record: dict[str, Any]) -> dict[str, Any]:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    enriched = dict(record)
    enriched.setdefault("logged_at", datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    line = json.dumps(enriched, sort_keys=True, separators=(",", ":")) + "\n"
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(line)
    return {
        "log_path": str(log_path),
        "run_id": enriched.get("run_id"),
        "bytes_written": len(line.encode("utf-8")),
    }


def log_run_and_push(
    repo_root: Path,
    cfg: KhepriConfig,
    record: dict[str, Any],
    *,
    log_rel_path: Path = DEFAULT_RUN_LOG_REL,
    remote: str = "origin",
    target_branch: str = "main",
) -> dict[str, Any]:
    """Append a run record in an isolated orchestrator worktree and push."""
    orch = cfg.agent("orchestrator")
    run_id = str(record.get("run_id") or uuid.uuid4().hex[:8])
    suffix = f"runlog-{re.sub(r'[^a-zA-Z0-9_-]', '', run_id)[:16]}"
    branch = f"{orch.handle}/pipeline-runlog-{suffix}"
    new_wt_script = repo_root / "scripts" / "new_worktree.sh"

    _git(repo_root, "fetch", remote, target_branch)
    res = subprocess.run(
        [
            "bash", str(new_wt_script), orch.handle, branch, suffix,
            "--base", f"{remote}/{target_branch}",
        ],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=True,
    )
    m = re.search(r"worktree:\s+(\S+)", res.stdout)
    if not m:
        raise RuntimeError(f"Could not parse worktree path from new_worktree.sh: {res.stdout}")
    wt = Path(m.group(1))

    common_dir = Path(
        _git(wt, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip()
    )
    main_checkout = common_dir.parent
    lock_path = common_dir / f"{cfg.project.slug}-push.lock"

    with lock_path.open("w", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        _git(wt, "fetch", remote, target_branch)
        _git(wt, "reset", "--hard", f"{remote}/{target_branch}")
        append_run_log(wt / log_rel_path, {**record, "run_id": run_id})
        _git(wt, "add", str(log_rel_path))
        papers_n = record.get("papers_attempted", 0)
        msg = (
            f"chore({orch.handle}): log claim pipeline run {run_id} ({papers_n} papers)\n\n"
            f"{cfg.coauthor_trailer}"
        )
        _git(wt, "commit", "-m", msg)
        _git(wt, "push", remote, f"HEAD:refs/heads/{target_branch}")
        pushed_sha = _git(wt, "rev-parse", "HEAD").stdout.strip()
        _git(wt, "fetch", remote, target_branch)
        _git(main_checkout, "worktree", "remove", str(wt))
        anc = _git(
            main_checkout, "merge-base", "--is-ancestor", branch, f"{remote}/{target_branch}", check=False
        )
        if anc.returncode == 0:
            _git(main_checkout, "branch", "-D", branch)

    return {"run_id": run_id, "log_path": str(log_rel_path), "pushed_sha": pushed_sha}
