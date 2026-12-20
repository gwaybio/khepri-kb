"""Manifest-driven refresh of an existing khepri repository (`khepri init --refresh`).

Every file khepri generates is classified by *owner*:

- **khepri-owned** (`scaffold.khepri_owned_*`, souls, gitconfigs, role skills, runtime bridges):
  khepri is the source of truth. Refresh rewrites them to the current templates.
- **PI-owned** (`scaffold.pi_owned_files`: README, governance YAMLs, METHODS, pyproject, ...):
  seeded once, then edited by the PI. Refresh updates them only when the PI never edited them.
- **Never touched** (anything not generated: claims, seeds, literature, agent skills, logs, custom
  workflows): refresh does not read or write them.

`.khepri/manifest.json` (commit it) records the khepri version and a SHA-256 for every file khepri
last wrote, which gives refresh a three-way comparison (last written / on disk / new template):

| owner  | on disk vs manifest      | new template differs | action                         |
|--------|--------------------------|----------------------|--------------------------------|
| khepri | unchanged                | yes                  | update                         |
| khepri | locally edited           | yes                  | BLOCK (``--force``: back up + update) |
| PI     | unchanged (never edited) | yes                  | update                         |
| PI     | edited                   | yes                  | keep; report drift (``--propose``) |
| either | missing                  | -                    | create                         |
| khepri | in manifest, no longer generated | -            | remove if unedited, else keep + warn |

Without a manifest (repos made before it existed) local edits cannot be told apart from old
templates: khepri-owned files are updated, PI-owned files that differ are only reported, git is
used to refuse overwriting uncommitted changes, and a warning says so. Refresh also refuses to run
on a manifest written by a newer khepri (a downgrade) unless forced.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from khepri import __version__

MANIFEST_REL = ".khepri/manifest.json"
BACKUP_REL = ".khepri/backup"
PROPOSED_REL = ".khepri/proposed"


@dataclass(frozen=True)
class Output:
    rel: str
    data: bytes
    owner: str  # "khepri" | "pi"
    executable: bool = False


@dataclass
class Plan:
    root: Path
    actions: list[tuple[str, str]] = field(default_factory=list)  # (action, rel)
    warnings: list[str] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)
    writes: list[Output] = field(default_factory=list)
    backups: list[str] = field(default_factory=list)
    removals: list[str] = field(default_factory=list)
    drift: list[str] = field(default_factory=list)
    manifest: dict = field(default_factory=dict)
    # rel -> (new output, "edited" | "drift", blocker text or ""): files a person may choose to overwrite
    decisions: dict[str, tuple[Output, str, str]] = field(default_factory=dict)

    def by_action(self) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for action, rel in self.actions:
            out.setdefault(action, []).append(rel)
        return out


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _version_tuple(v: str) -> tuple[int, ...]:
    parts = []
    for p in v.split("."):
        digits = "".join(ch for ch in p if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


def load_manifest(root: Path) -> dict | None:
    path = root / MANIFEST_REL
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return None
    return data if isinstance(data, dict) and isinstance(data.get("files"), dict) else None


def _git_dirty(root: Path) -> set[str] | None:
    """Repo-relative paths with uncommitted changes (None when root is not a git work tree)."""
    try:
        res = subprocess.run(["git", "-C", str(root), "status", "--porcelain", "-z", "--untracked-files=no"],
                             capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return None
    dirty: set[str] = set()
    for entry in res.stdout.decode("utf-8", "replace").split("\0"):
        if len(entry) > 3:
            dirty.add(entry[3:])
    return dirty


def make_plan(root: Path, outputs: list[Output], *, force: bool = False,
              notes: list[str] | None = None, renames: dict[str, str] | None = None) -> Plan:
    """Compare the repo with the outputs khepri would generate now; nothing is written.

    ``renames`` maps new path prefixes to the old ones a pending layout migration will move
    (e.g. ``{"knowledge-graph/": "knowledge_graph/"}``) so a dry run compares the right files.
    """
    plan = Plan(root=root)
    plan.warnings.extend(notes or [])
    manifest = load_manifest(root)
    old_files: dict[str, dict] = (manifest or {}).get("files", {})
    dirty = _git_dirty(root)

    if manifest is None:
        plan.warnings.append(
            f"No {MANIFEST_REL}: this repo predates refresh manifests, so local edits to khepri-owned files "
            "cannot be detected. They are replaced with the current templates; review `git diff` before "
            "committing. Commit the manifest written by this refresh so the next one is exact."
        )
    else:
        made_by = str(manifest.get("khepri_version", "0"))
        if _version_tuple(made_by) > _version_tuple(__version__):
            msg = (f"Manifest was written by khepri {made_by}, newer than the installed {__version__}: refreshing "
                   "would downgrade the harness. Run `uv sync` / `uv lock --upgrade-package khepri-kb` first.")
            (plan.warnings if force else plan.blockers).append(msg + (" (forced)" if force else ""))
    if dirty is None:
        plan.warnings.append("Not a git work tree: refresh cannot check for uncommitted changes.")

    new_manifest: dict[str, dict] = {}
    for out in outputs:
        path = root / out.rel
        for new_prefix, old_prefix in (renames or {}).items():
            if out.rel.startswith(new_prefix) and not path.exists():
                path = root / (old_prefix + out.rel[len(new_prefix):])
        new_hash = sha256(out.data)
        current = path.read_bytes() if path.is_file() else None
        base = old_files.get(out.rel, {}).get("sha256")
        cur_hash = sha256(current) if current is not None else None

        if current is None:
            plan.actions.append(("create", out.rel))
            plan.writes.append(out)
            new_manifest[out.rel] = {"owner": out.owner, "sha256": new_hash}
            continue
        if cur_hash == new_hash:
            plan.actions.append(("unchanged", out.rel))
            new_manifest[out.rel] = {"owner": out.owner, "sha256": new_hash}
            continue

        if out.owner == "khepri":
            locally_edited = base is not None and cur_hash != base
            uncommitted = dirty is not None and out.rel in dirty
            if locally_edited or uncommitted:
                why = "edited since khepri last wrote it" if locally_edited else "has uncommitted changes"
                if force:
                    plan.warnings.append(f"{out.rel} {why}; backed up to {BACKUP_REL}/ and replaced (--force).")
                    plan.backups.append(out.rel)
                else:
                    msg = (f"{out.rel} is khepri-owned but {why}. Move the change into khepri-kb (or a "
                           "non-generated file), discard it, or re-run with --force to back it up and replace it.")
                    plan.blockers.append(msg)
                    plan.decisions[out.rel] = (out, "edited", msg)
                    new_manifest[out.rel] = old_files.get(out.rel, {"owner": out.owner, "sha256": cur_hash})
                    continue
            plan.actions.append(("update", out.rel))
            plan.writes.append(out)
            new_manifest[out.rel] = {"owner": out.owner, "sha256": new_hash}
        else:  # PI-owned
            if base is not None and cur_hash == base:
                plan.actions.append(("update (never edited)", out.rel))
                plan.writes.append(out)
                new_manifest[out.rel] = {"owner": out.owner, "sha256": new_hash}
            else:
                plan.actions.append(("drift (kept)", out.rel))
                plan.drift.append(out.rel)
                plan.decisions[out.rel] = (out, "drift", "")
                if base is not None:
                    new_manifest[out.rel] = {"owner": out.owner, "sha256": base}

    generated = {o.rel for o in outputs}
    for rel, meta in old_files.items():
        if rel in generated or meta.get("owner") != "khepri":
            continue
        path = root / rel
        if not path.is_file():
            continue
        if sha256(path.read_bytes()) == meta.get("sha256"):
            plan.actions.append(("remove (no longer generated)", rel))
            plan.removals.append(rel)
        else:
            plan.actions.append(("orphan kept (edited)", rel))
            plan.warnings.append(f"{rel} is no longer generated by khepri but was edited locally; kept. "
                                 "Delete it or move its content somewhere khepri does not own.")
            new_manifest[rel] = meta
    plan.manifest = {"khepri_version": __version__, "files": dict(sorted(new_manifest.items()))}
    return plan


def apply_plan(plan: Plan, write) -> list[Path]:
    """Back up, write, remove and record the manifest; ``write(path, data, executable)`` does the write."""
    root = plan.root
    written: list[Path] = []
    if plan.backups:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        for rel in plan.backups:
            dst = root / BACKUP_REL / stamp / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(root / rel, dst)
    for out in plan.writes:
        written.append(write(root / out.rel, out.data, out.executable))
    for rel in plan.removals:
        (root / rel).unlink()
        parent = (root / rel).parent
        while parent != root and parent.is_dir() and not any(parent.iterdir()):
            parent.rmdir()
            parent = parent.parent
    mpath = root / MANIFEST_REL
    mpath.parent.mkdir(parents=True, exist_ok=True)
    mpath.write_text(json.dumps(plan.manifest, indent=2) + "\n", encoding="utf-8")
    written.append(mpath)
    return written


def format_plan(plan: Plan, *, verbose: bool = False) -> str:
    lines: list[str] = []
    groups = plan.by_action()
    order = ["create", "update", "update (never edited)", "remove (no longer generated)",
             "drift (kept)", "orphan kept (edited)", "unchanged"]
    for action in order:
        rels = groups.get(action, [])
        if not rels:
            continue
        lines.append(f"{action}: {len(rels)}")
        if action != "unchanged" or verbose:
            show = rels if (verbose or len(rels) <= 25) else rels[:25]
            lines += [f"  {r}" for r in show]
            if len(show) < len(rels):
                lines.append(f"  ... {len(rels) - len(show)} more (--verbose)")
    for w in plan.warnings:
        lines.append(f"WARNING: {w}")
    for b in plan.blockers:
        lines.append(f"BLOCKED: {b}")
    return "\n".join(lines)


def edited_owned_files(root: Path) -> list[str] | None:
    """khepri-owned files whose content differs from what khepri last wrote (None: no manifest)."""
    manifest = load_manifest(root)
    if manifest is None:
        return None
    out = []
    for rel, meta in manifest["files"].items():
        path = root / rel
        if meta.get("owner") == "khepri" and path.is_file() and sha256(path.read_bytes()) != meta.get("sha256"):
            out.append(rel)
    return sorted(out)


def file_diff(root: Path, out: Output, *, max_lines: int = 400) -> str:
    """Unified diff from the file on disk to the template khepri would write."""
    import difflib

    path = root / out.rel
    old = path.read_bytes().decode("utf-8", "replace").splitlines(keepends=True) if path.is_file() else []
    new = out.data.decode("utf-8", "replace").splitlines(keepends=True)
    lines = list(difflib.unified_diff(old, new, f"{out.rel} (yours)", f"{out.rel} (khepri template)"))
    if len(lines) > max_lines:
        lines = lines[:max_lines] + [f"... diff truncated ({len(lines) - max_lines} more lines)\n"]
    return "".join(lines) or "(no textual difference)\n"


def decide(plan: Plan, rel: str, overwrite: bool) -> None:
    """Record a person's answer for one file in ``plan.decisions`` (overwrite = back up + replace)."""
    out, kind, blocker = plan.decisions.pop(rel)
    if not overwrite:
        if kind == "edited":
            plan.blockers.remove(blocker)
            plan.actions.append(("kept (your edit; refresh will ask again)", rel))
        return
    if kind == "edited":
        plan.blockers.remove(blocker)
    else:
        plan.drift.remove(rel)
    plan.actions = [(a, r) for a, r in plan.actions if r != rel] + [("overwrite (backed up)", rel)]
    plan.backups.append(rel)
    plan.writes.append(out)
    plan.manifest["files"][rel] = {"owner": out.owner, "sha256": sha256(out.data)}


def resolve_interactively(plan: Plan, ask, emit) -> bool:
    """Ask about each edited khepri-owned file and each drifting PI-owned file.

    ``ask(prompt) -> str`` reads an answer; ``emit(text)`` prints. Answers: y = back up and overwrite,
    n = keep yours, d = show the diff, a = overwrite this and all remaining, q = abort the refresh.
    Returns False when the person aborts.
    """
    pending = sorted(plan.decisions, key=lambda r: (plan.decisions[r][1] != "edited", r))
    if not pending:
        return True
    emit(f"\n{len(pending)} file(s) differ from the current khepri templates and need a decision.")
    all_yes = False
    for rel in pending:
        out, kind, _ = plan.decisions[rel]
        label = ("khepri-owned, edited locally" if kind == "edited"
                 else "PI-owned, edited (or not tracked yet)")
        if all_yes:
            decide(plan, rel, True)
            continue
        emit(f"\n{rel}  [{label}]")
        while True:
            answer = (ask("Overwrite with the khepri template? [y]es (back up) / [n]o, keep mine / [d]iff / "
                          "[a]ll remaining / [q]uit: ") or "").strip().lower()[:1]
            if answer == "d":
                emit(file_diff(plan.root, out))
                continue
            if answer == "q":
                return False
            if answer in ("y", "a"):
                all_yes = answer == "a"
                decide(plan, rel, True)
                break
            if answer == "n":
                decide(plan, rel, False)
                break
    return True
