# Python patterns

## Use stdlib over hand-rolled data tables
Prefer stdlib functions that already handle edge cases over a manually-constructed lookup dict.

Date parsing — PubMed `PubDate` XML contains month as either a numeric string (`"8"`) or a 3-letter abbreviation (`"Aug"`):
```python
from datetime import datetime
month_fmt = "%m" if month_text.isdigit() else "%b"
if day_text.isdigit():
    parsed = datetime.strptime(f"{year_text}-{month_text}-{day_text}", f"%Y-{month_fmt}-%d")
else:
    parsed = datetime.strptime(f"{year_text}-{month_text}", f"%Y-{month_fmt}")
pubdate = parsed.date().isoformat()
```
Wrap in `try/except (ValueError, TypeError)` and return `None` for malformed or absent fields.

## Use established libraries for identifier and format parsing
Before writing a parser for a structured identifier, search for an established library — hand-rolled regex over DOIs, PMIDs, URLs is fragile on edge cases the library already handles.

**idutils** (pip: `idutils`):
```python
import idutils
clean_doi  = idutils.normalize_doi("DOI:10.1016/0092-8674(90)90024-9")  # handles parens
clean_pmid = idutils.normalize_pmid("2116237")
bool(idutils.is_doi("10.1056/NEJMoa1912735"))   # validate before inserting
```
Common trap: DOIs containing parentheses break naive regex patterns. `idutils.normalize_doi` handles them. When extracting a DOI from free text that may wrap it in parens, use balanced-paren stripping:
```python
doi_raw = doi_raw.rstrip(',;')
while doi_raw.endswith(')') and doi_raw.count('(') < doi_raw.count(')'):
    doi_raw = doi_raw[:-1]
```
Then validate: `idutils.is_doi(doi_raw)` returns `False` for `"pending"`, `"N/A"`, bare words — set `doi = None` rather than passing junk to `normalize_doi()`.

**PubMed / NCBI** — use `Bio.Entrez` (biopython) when it is in the dependencies:
```python
from Bio import Entrez
Entrez.email = "{{pi_email}}"  # required by NCBI
handle = Entrez.esummary(db="pubmed", id="32187457")
record = Entrez.read(handle)[0]
title = record["Title"]
year  = record["PubDate"][:4]
doi   = record.get("DOI", "")
```
Do not reach for `urllib.request` to call NCBI endpoints from new repo code — biopython ships rate-limiting, XML parsing, and retry logic. (For a single paper's metadata, `khepri verify-paper` and `khepri fetch` already do this.)

## PyPI package names for biomedical tools
| Public name | PyPI package | Import |
|---|---|---|
| Biolink Model Toolkit (BMT) | `bmt` | `import bmt; bmt.Toolkit()` |
| marker / marker-pdf | `marker-pdf` | `from marker.converters.pdf import PdfConverter` |
| idutils | `idutils` | `import idutils` |

Verify with `uv pip install <name>` before declaring in `pyproject.toml`. `biolink-model-toolkit` does not exist on PyPI — the correct package is `bmt`.

## Heavy optional dependencies in pyproject.toml
Dependencies that bring large transitive packages (PyTorch, transformers, etc.) belong in `[project.optional-dependencies]`, not in `dependencies`, when only needed for one specialised workflow or would exceed CI job timeouts:
```toml
[project.optional-dependencies]
ocr = [
    # ~4GB install (PyTorch + transformers). Only {{extractor.name}} needs this.
    # Install: uv sync --extra ocr
    "marker-pdf>=2.2.0",
]
```
Document the install command in the guide for the agent that uses it.

## csv.writer: always specify lineterminator
`csv.writer` writes `\r\n` by default. To get Unix `\n` endings that diff cleanly in git:
```python
with open(path, "w", newline="", encoding="utf-8") as fh:
    writer = csv.writer(fh, lineterminator="\n")
    writer.writerow(["col1", "col2"])
    writer.writerows(rows)
```
Verify: `head -3 file.csv | cat -A` should show `$` at line ends, not `^M$`.

## Exclusive rebuild lock — use fcntl.flock, not lock files
Hand-rolled lock files are broken: a crashed owner blocks forever, and PID-file staleness checks race. Use `fcntl.flock` — the kernel drops it when the owner exits for any reason:
```python
import fcntl, os, time
fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o644)   # never unlink it
try:
    deadline = time.monotonic() + WAIT_SECONDS
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB); break
        except BlockingIOError:
            if time.monotonic() >= deadline:
                raise TimeoutError("waiting for another rebuild") from None
            time.sleep(0.1)
    build_locked()   # freshness re-check + build + atomic publish + tmp cleanup
finally:
    os.close(fd)     # releases the lock
```
Rules: hold the lock across freshness re-check, build, atomic publish AND temp-file cleanup; a waiter must re-check freshness after acquiring (another builder may have finished); callers must turn rebuild failure into an explicit error, never a stale answer.

Test concurrency with real separate processes: SIGKILL the owner mid-build and confirm the next caller proceeds; start N callers on a missing DB and assert exactly one build ran. Launch children with `.venv/bin/python` — `uv run` adds a wrapper that makes timing and kill-by-PID unreliable. When stubbing, patch the name on the module under test, not on a shared stdlib module.

## Atomic file publish for concurrent readers
Build to a `.tmp` sibling, then publish with `os.rename()` — POSIX rename is atomic:
```python
import os
tmp_path = target.with_suffix(".tmp")  # declare BEFORE try so finally can clean up
try:
    # ... write all content to tmp_path ...
    tmp_con.commit(); tmp_con.close()
    os.rename(tmp_path, target)
finally:
    tmp_path.unlink(missing_ok=True)  # no-op if renamed; cleanup on failure
```
Freshness re-check under the lock — after acquiring, re-read the stored commit hash. If another builder finished first, return early without rebuilding:
```python
if target.exists():
    try:
        con = sqlite3.connect(f"file:{target}?mode=ro", uri=True)
        cached = con.execute("SELECT value FROM meta WHERE key='commit'").fetchone()
        con.close()
        if cached and cached[0] == _git_head():
            return   # another builder beat us; DB is fresh
    except Exception:
        pass   # unreadable — rebuild anyway
```

**Snapshot/capture files written by a CLI**: never document shell redirection (`tool > snapshot.json`) — the shell truncates the existing file BEFORE the tool starts. Give the tool an `--output PATH` option: validate the payload, create a temp in the SAME directory as the target (`tempfile.mkstemp(dir=target.parent, prefix='.'+name, suffix='.tmp')`), then `os.replace(tmp, target)`; unlink the temp on any exception. A capture mode must exit non-zero when its source is unavailable.

## Atomic file lock via OS rename
When two callers may try to process the same file concurrently, use `os.rename()` as a lightweight lock — POSIX rename is atomic:
```python
import os
src  = Path("claims/pending/pending_abc123.json")
lock = src.with_suffix(".lock")
os.rename(src, lock)   # atomic — second caller gets FileNotFoundError here
try:
    claim = json.loads(lock.read_text())
    # ... write destination file ...
    lock.unlink()
except Exception:
    os.rename(lock, src)  # restore on failure so the claim is not lost
    raise
```

## sys.path insert for cross-directory script imports
When a script invoked as `uv run python scripts/foo.py` tries to `from scripts.bar import fn`, Python fails because the repo root is not on `sys.path`. Insert it scoped to the function that needs it:
```python
from pathlib import Path
REPO_ROOT = Path(__file__).parent.parent  # adjust depth as needed
def _rebuild() -> None:
    import sys as _sys
    _sys.path.insert(0, str(REPO_ROOT))
    from scripts.rebuild_db import build  # noqa: PLC0415
    build()
```

## TYPE_CHECKING guard for optional or runtime-unavailable imports
When a dependency is optional but only needed for type annotations, `try/except ImportError` with `ClassName = None` causes Pyright errors. Use `TYPE_CHECKING` with `from __future__ import annotations`:
```python
from __future__ import annotations
from typing import TYPE_CHECKING
if TYPE_CHECKING:
    from neo4j import Session  # only imported by type checker, never at runtime

def accept_claim(pending_id: str, session: Session) -> str:
    ...
```
Also guard against None returns: `neo4j.Result.single()` returns `Optional[Record]`. Subscripting directly crashes; always check and raise a clear error.

## String-keyed caches: use full-text keys, not truncated prefixes
Truncating a cache key to N characters causes silent collisions when two distinct inputs share an N-character prefix:
```python
# BAD: cache_key = raw_ref[:100]
cache_key = raw_ref   # use the full string; hash if size is a concern
# hash alternative:
import hashlib
cache_key = hashlib.sha256(raw_ref.encode()).hexdigest()
```

## SQLite: nullable UNIQUE columns and ON CONFLICT targets
SQLite allows multiple `NULL` values in a `UNIQUE` column — NULLs are not considered equal:
```sql
CREATE TABLE papers (
    pmid  TEXT UNIQUE,  -- NULL for DOI-only rows; multiple NULLs allowed
    doi   TEXT UNIQUE,  -- NULL for PMID-only rows
    title TEXT
);
```
Do NOT use `PRIMARY KEY` for a nullable column — it implies `NOT NULL`.

`ON CONFLICT(column)` requires a true UNIQUE constraint, NOT a partial index. `CREATE UNIQUE INDEX ... WHERE col IS NOT NULL` does not create a constraint that `ON CONFLICT` can target — declare `col TEXT UNIQUE` on the column itself.

## Keep stdout clean for JSON-producing scripts
Route diagnostic messages to `stderr` when the script's primary output is JSON consumed by a caller:
```python
print(f"Rebuilt {db_path} — {count} papers", file=sys.stderr)  # diagnostics
print(json.dumps(result, indent=2))   # JSON payload → stdout
```
Also applies to rebuild-on-stale patterns: when a lookup call triggers an automatic rebuild, the rebuild prints only to stderr.

## README live-stats cron pattern
`khepri stats` implements this; keep the same rules for any repo-local script with a similar job.
1. **Anchors** — delimit the block with HTML comments so regex replacement is unambiguous (`<!-- STATS_START -->` … `<!-- STATS_END -->`). Replace with `re.sub(r'<!-- STATS_START -->.*?<!-- STATS_END -->', new_block, text, flags=re.DOTALL)`. Exit 0 with a no-op message when nothing changed — prevents spurious commits.
2. **Data sources** — derive counts from primary files. "Papers processed" = unique `source_pmid`/`source_doi` across all claim JSON files, not a tracking table: `seen = {c.get('source_pmid') or c.get('source_doi') for c in all_claims}; papers = len(seen)`.
3. **Provenance CSV** — accepted claims only, 3 columns (`source_pmid`, `source_doi`, `claim_id`); a `status` column is redundant when the file is accepted-only. Regenerate on every cron run.
4. **Script, not inline bash** — put the logic in a script or command for local testability. The cron workflow just calls it and commits if changed.
5. **Permissions** — the cron job needs `permissions: contents: write`. The commit step must set git identity explicitly; the checkout action does not persist it.

## Gating a spec against an external vocabulary (bmt / Biolink)
Write the check as a standalone script (e.g. `check_biolink_mappings.py`) with exit 0 ok / 1 problems / 2 could-not-run. Never let "could not run" print OK. Inject the library behind a tiny adapter class so tests use a fake model offline, plus a couple of live tests that skip when the model cannot be downloaded.

bmt API facts:
- `Toolkit().get_element(x)` accepts spaced names (`"has gene product"`) as well as CURIEs — enforce `biolink:snake_case` spelling yourself with a regex.
- `is_predicate()` tells predicates from other elements.
- A qualifier slot's permissible values: `tk.view.get_enum(slot.range).permissible_values` (cast keys to `str`; a slot whose range is not an enum has none).
- `tk.get_model_version()` lets you pin the version (`--expect-version`, set in the workflow so a bmt upgrade is reviewed).

When the spec states one mapping in two places, check that they agree in BOTH directions. Findings about a downstream writer/guide owned by another agent: reply inline that it is valid and out of scope, name the correct change, do not edit the file, pass to {{orchestrator.name}}.

Prove the gate: run it against the pre-fix spec from git (`git show <sha>:path`) and against a deliberately broken copy, and show the exit codes.

Config-driven validators: malformed spec entries (wrong type, unknown key) raise a clear error exiting 2, and a status/value the spec does not name defaults to FAIL — nothing slips through on an unhandled case.

Mutation list for a validator rule: rule not called, rule applied to the wrong population (primary, pending), threshold off by one in both directions, each enforcement branch removed, block-missing tolerated, schema enum dropped. Write the mutants as a script that restores the file in a `finally`.
