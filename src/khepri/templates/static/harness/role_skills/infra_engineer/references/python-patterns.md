# Python patterns

## Prefer established libraries for identifiers and formats
Before writing a parser for a structured identifier (DOI, PMID, URL) or a date field, look for a stdlib function or an established library: hand-rolled regex and lookup tables break on edge cases (DOIs containing parentheses, month as `"8"` or `"Aug"`). Validate before normalizing and set the value to `None` for junk (`"pending"`, `"N/A"`) rather than passing it on. Verify a package name with `uv pip install <name>` before declaring it in `pyproject.toml` (the Biolink Model Toolkit is `bmt`). Dependencies with large transitive installs belong in `[project.optional-dependencies]`, with the install command documented for the agent that needs it.

## csv.writer: always specify lineterminator
`csv.writer` writes `\r\n` by default. For Unix endings that diff cleanly:
```python
with open(path, "w", newline="", encoding="utf-8") as fh:
    writer = csv.writer(fh, lineterminator="\n")
```
Verify: `head -3 file.csv | cat -A` shows `$` at line ends, not `^M$`.

## Exclusive rebuild lock — use fcntl.flock, not lock files
Hand-rolled lock files are broken: a crashed owner blocks forever, and PID-file staleness checks race. The kernel drops an `flock` when the owner exits for any reason:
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
    os.close(fd)
```
Hold the lock across freshness re-check, build, atomic publish AND temp cleanup; a waiter must re-check freshness after acquiring (another builder may have finished); callers turn rebuild failure into an explicit error, never a stale answer. Test with real separate processes (SIGKILL the owner mid-build; start N callers and assert exactly one build ran), launched with `.venv/bin/python` — `uv run` adds a wrapper that makes timing and kill-by-PID unreliable.

## Atomic file publish
Build to a temp sibling in the SAME directory, then `os.replace(tmp, target)` (atomic on POSIX); declare the temp path before `try` and unlink it in `finally` (no-op after the rename).

**Files written by a CLI**: never document shell redirection (`tool > snapshot.json`) — the shell truncates the existing file BEFORE the tool starts. Give the tool `--output PATH`: validate the payload, `tempfile.mkstemp(dir=target.parent)`, `os.replace`; unlink the temp on any exception. A capture mode must exit non-zero when its source is unavailable.

`os.rename(src, src.with_suffix(".lock"))` is a lightweight claim on a file two callers may process: the second gets `FileNotFoundError`. Rename it back on failure so nothing is lost.

## TYPE_CHECKING guard for optional imports
For a dependency only needed in annotations, use `from __future__ import annotations` and `if TYPE_CHECKING: from neo4j import Session` instead of `try/except ImportError` with `Session = None`. `neo4j.Result.single()` returns `Optional[Record]`: check for `None` and raise a clear error before subscripting.

## Cache keys: full text, not truncated prefixes
`raw[:100]` as a key silently collides when two inputs share a prefix. Use the full string, or `hashlib.sha256(raw.encode()).hexdigest()`.

## Keep stdout clean for JSON-producing scripts
Diagnostics go to `stderr` (`print(..., file=sys.stderr)`) when stdout is a JSON payload a caller parses, including messages from automatic rebuilds.

## Gating a spec against an external vocabulary (bmt / Biolink)
Write the check as a standalone script (e.g. `check_biolink_mappings.py`) with exit 0 ok / 1 problems / 2 could-not-run. Never let "could not run" print OK. Inject the library behind a tiny adapter so tests use a fake model offline, plus a couple of live tests that skip when the model cannot be downloaded.

bmt API facts:
- `Toolkit().get_element(x)` accepts spaced names (`"has gene product"`) as well as CURIEs — enforce `biolink:snake_case` spelling yourself with a regex.
- `is_predicate()` tells predicates from other elements.
- A qualifier slot's permissible values: `tk.view.get_enum(slot.range).permissible_values` (cast keys to `str`; a non-enum range has none).
- `tk.get_model_version()` lets you pin the version (`--expect-version`, set in the workflow so a bmt upgrade is reviewed).

When the spec states one mapping in two places, check that they agree in BOTH directions. Findings about a file owned by another agent: reply that it is valid and out of scope, name the correct change, do not edit the file, pass to {{orchestrator.name}}.

Prove the gate: run it against the pre-fix spec from git (`git show <sha>:path`) and against a deliberately broken copy, and show the exit codes.

Config-driven validators: malformed spec entries (wrong type, unknown key) raise a clear error exiting 2, and a status/value the spec does not name defaults to FAIL.

Mutation list for a validator rule: rule not called, rule applied to the wrong population (primary, pending), threshold off by one in both directions, each enforcement branch removed, block-missing tolerated, schema enum dropped. Write the mutants as a script that restores the file in a `finally`.
