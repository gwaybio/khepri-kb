#!/usr/bin/env python3
"""Mechanical drift check between an upstream harness repo (nf1-swarm) and khepri-kb.

Upstream is where harness changes land first; khepri-kb is the disease-agnostic
backport target. This script produces the *mechanical* half of a drift report:

  1. Scaffolds a fresh repo with the installed khepri-kb (`khepri init`) into a temp dir.
  2. Diffs upstream files against their khepri counterpart after normalizing
     upstream-specific tokens (bot names -> role handles, slug, PI, env vars).
  3. Lists upstream commits since --since that touch harness paths, tagged with
     the khepri target each touched file maps to (or UNMAPPED).
  4. Inventories upstream harness files that have no khepri counterpart.

Whether a commit is already ported, generic, or disease-specific is a judgement
call; record that in the hand-written report, not here.

Usage (from the khepri-kb checkout):
  uv run python scripts/harness_drift.py --upstream ~/repos/nf1-swarm \
      --since 9e043c8f1 --out docs/drift/mechanical.md
"""
from __future__ import annotations

import argparse
import difflib
import re
import subprocess
import sys
import tempfile
from pathlib import Path

# Upstream bot name -> khepri role handle.
BOT_TO_ROLE = {
    "graude": "orchestrator",
    "dirk": "extractor",
    "otto": "grounder",
    "archie": "verifier",
    "rey": "curator",
    "stan": "statistician",
    "kim": "graph-builder",
    "emily": "infra-engineer",
    "milo": "devops",
}

# khepri role handle -> role-skill base name (khepri.templates.harness.SKILL_BASES, keyed by handle).
ROLE_SKILL_BASE = {
    "orchestrator": "swarm-orchestration", "extractor": "extract-claims", "grounder": "ground-claims",
    "verifier": "verify-claims", "curator": "curate-claims", "statistician": "score-confidence",
    "graph-builder": "graph-migrations", "infra-engineer": "git-commit-and-ci-editing",
    "devops": "swarm-operations",
}

# Upstream path (or regex) -> khepri counterpart. kind:
#   static   copied verbatim from src/khepri/templates/static (diff is meaningful)
#   template rendered by src/khepri/templates/*.py (diff is meaningful after normalizing)
#   core     re-implemented as a khepri.core module / CLI command (diff not meaningful)
MAPPING: list[tuple[str, str, str]] = [
    (r"scientific-governance/claim-validation-harness/(claim_validator|check_cited_pmids|check_biolink_mappings|check_cypher)\.py",
     r"scientific-governance/claim-validation-harness/\1.py", "static"),
    (r"knowledge-graph/schema/(constraints|indexes)\.cypher", r"knowledge_graph/schema/\1.cypher", "static"),
    (r"site/assets/(app\.js|style\.css)", r"site/assets/\1", "static"),
    (r"site/template\.html", r"site/template.html", "template"),
    (r"AGENTS\.md", "AGENTS.md", "template"),
    (r"DESIGN\.md", "DESIGN.md", "template"),
    (r"METHODS\.md", "METHODS.md", "template"),
    (r"claims/schema\.json", "claims/schema.json", "template"),
    (r"scientific-governance/scientific-claim-rules/(\w+)\.yaml", r"scientific-governance/scientific-claim-rules/\1.yaml", "template"),
    (r"\.github/CODEOWNERS", ".github/CODEOWNERS", "template"),
    (r"\.github/ISSUE_TEMPLATE/paper_read\.yml", ".github/ISSUE_TEMPLATE/paper_read.yml", "template"),
    (r"\.github/workflows/(ci|update-stats|pages|cited-pmids|biolink-mappings)\.yml", r".github/workflows/\1.yml", "template"),
    (r"scripts/(new_worktree|enforce_coauthor|refuse_main_push|sync_shared_checkout)\.sh", r"scripts/\1.sh", "template"),
    (r"scripts/workflows/claim_pipeline\.py", "scripts/workflows/claim_pipeline.py", "template"),
    (r"\.agents/rules/hermes-personas\.md", ".agents/rules/khepri-personas.md", "template"),
    (r"\.hermes/profiles/(\w+)/(SOUL\.md|gitconfig)", "ROLE:.hermes/profiles/{role}/\\2", "template"),
    (r"\.hermes/agentic_harness/skills/role_skills/(\w+)/[^/]+/(SKILL\.md|references/[^/]+\.md)",
     "ROLE:.hermes/agentic_harness/skills/role_skills/{role}/{skill}/\\2", "template"),
    (r"\.hermes/agentic_harness/skills/README\.md", ".hermes/agentic_harness/skills/README.md", "template"),
    (r"\.agents/skills\.json", ".agents/skills.json", "template"),
    (r"scripts/build_graph\.py", "khepri.core.graph_builder (khepri build-graph)", "core"),
    (r"scripts/reserve_claim_id\.py", "khepri.core.ids (khepri ids)", "core"),
    (r"scripts/claim_pipeline_queue\.py", "khepri.core.queue (khepri queue)", "core"),
    (r"scripts/update_stats\.py", "khepri.core.stats (khepri stats)", "core"),
    (r"scripts/build_pages\.py", "khepri.core.pages (khepri pages)", "core"),
    (r"literature/plots\.py", "khepri.core.plots (khepri plots)", "core"),
    (r"scripts/check_claim_folders\.py", "khepri.core.validator (khepri validate)", "core"),
]

HARNESS_PATHS = [
    "AGENTS.md", ".agents", ".hermes", "scripts", "scientific-governance", "claims/schema.json",
    "DESIGN.md", "METHODS.md", ".github", "knowledge-graph/schema", "literature/plots.py",
    "literature/fetcher.py", "site", "pyproject.toml", ".pre-commit-config.yaml", ".pr_agent.toml",
]
AUTOMATED_SUBJECT = re.compile(r"^(chore\(stats\)|curation\(|claim\(|chore\(graude\): log claim pipeline run)")
SKIP_FILE = re.compile(r"^(claims/(accepted|pending|rejected|secondary)/|docs/.*\.png$|literature/.*\.(png|csv)$|uv\.lock$)")


def sh(cmd: list[str], cwd: Path) -> str:
    return subprocess.run(cmd, cwd=cwd, check=True, capture_output=True, text=True).stdout


def map_path(up: str) -> tuple[str, str] | None:
    for pat, target, kind in MAPPING:
        m = re.fullmatch(pat, up)
        if not m:
            continue
        if target.startswith("ROLE:"):
            bot = m.group(1)
            if bot not in BOT_TO_ROLE:
                return None
            role = BOT_TO_ROLE[bot]
            skill = f"drift-kb-{ROLE_SKILL_BASE[role]}"
            return m.expand(target[5:].replace("{role}", role).replace("{skill}", skill)), kind
        return (m.expand(target) if "\\" in target else target), kind
    return None


def normalizer(slug: str, pi_name: str, pi_github: str):
    subs = [
        (re.compile(r"NF1_ALLOW_MAIN_PUSH"), "KHEPRI_ALLOW_MAIN_PUSH"),
        (re.compile(r"NF1_BUILD_LIVE"), "KHEPRI_BUILD_LIVE"),
        (re.compile(r"nf1-swarm\.bot"), f"{slug}.bot"),
        (re.compile(r"nf1-swarm", re.I), slug),
        (re.compile(re.escape(pi_name)), "<PI>"),
        (re.compile("@?" + re.escape(pi_github)), "<PI_GITHUB>"),
    ]
    for bot, role in BOT_TO_ROLE.items():
        subs.append((re.compile(rf"\b{bot}\b", re.I), role))

    def norm(text: str) -> list[str]:
        for rx, rep in subs:
            text = rx.sub(rep, text)
        return text.splitlines()

    return norm


def scaffold(tmp: Path) -> Path:
    cfg = tmp / "khepri.yaml"
    cfg.write_text(
        "version: 1\nproject:\n  slug: drift-kb\n  github_repo: example/drift-kb\n  pi_name: Drift PI\n"
        "  pi_email: pi@example.org\n  pi_github: driftpi\ndisease:\n  name: Drift Disease\n  short_name: DD\n",
        encoding="utf-8",
    )
    out = tmp / "scaffold"
    subprocess.run([sys.executable, "-m", "khepri.cli", "init", str(out), "--config", str(cfg)],
                   check=True, capture_output=True, text=True)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("--upstream", type=Path, required=True)
    ap.add_argument("--since", default=None,
                    help="Upstream commit last synced into khepri-kb (default: the SHA in UPSTREAM_SYNC).")
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--pi-name", default="Gregory Way")
    ap.add_argument("--pi-github", default="gwaybio")
    ns = ap.parse_args()
    if ns.since is None:
        sync = Path(__file__).resolve().parents[1] / "UPSTREAM_SYNC"
        fields = sync.read_text(encoding="utf-8").split() if sync.is_file() else []
        if len(fields) < 2:
            ap.error("--since is required when UPSTREAM_SYNC is missing")
        ns.since = fields[1]
    up = ns.upstream.resolve()
    head = sh(["git", "rev-parse", "--short", "HEAD"], up).strip()
    lines: list[str] = [f"# Mechanical harness drift: {up.name}@{head} vs khepri-kb (since {ns.since})", ""]

    with tempfile.TemporaryDirectory() as td:
        sc = scaffold(Path(td))
        norm_up = normalizer("drift-kb", ns.pi_name, ns.pi_github)
        norm_k = normalizer("drift-kb", "Drift PI", "driftpi")

        # 1. File-level diffs for static/template counterparts
        lines += ["## 1. File diffs (upstream normalized vs fresh scaffold)", "",
                  "| upstream file | khepri file | kind | upstream lines | khepri lines | changed lines |",
                  "|---|---|---|---:|---:|---:|"]
        tracked = sh(["git", "ls-files"] + HARNESS_PATHS, up).splitlines()
        unmapped: list[str] = []
        for f in sorted(tracked):
            mp = map_path(f)
            if mp is None:
                if not SKIP_FILE.match(f):
                    unmapped.append(f)
                continue
            target, kind = mp
            if kind == "core":
                lines.append(f"| `{f}` | {target} | core | {len((up / f).read_text(errors='ignore').splitlines())} | — | n/a |")
                continue
            kp = sc / target
            a = norm_up((up / f).read_text(errors="ignore"))
            if not kp.is_file():
                lines.append(f"| `{f}` | `{target}` (missing) | {kind} | {len(a)} | 0 | {len(a)} |")
                continue
            b = norm_k(kp.read_text(errors="ignore"))
            changed = sum(1 for d in difflib.unified_diff(a, b, lineterm="", n=0)
                          if d[:1] in "+-" and not d.startswith(("+++", "---")))
            lines.append(f"| `{f}` | `{target}` | {kind} | {len(a)} | {len(b)} | {changed} |")

        # 2. Commits since last sync
        lines += ["", f"## 2. Upstream harness commits since {ns.since}", ""]
        log = sh(["git", "log", "--no-merges", "--reverse", "--format=%h|%cs|%an|%s",
                  f"{ns.since}..HEAD", "--"] + HARNESS_PATHS, up).splitlines()
        n = 0
        for entry in log:
            h, date, author, subject = entry.split("|", 3)
            if AUTOMATED_SUBJECT.match(subject):
                continue
            files = [x for x in sh(["git", "show", "--name-only", "--format=", h], up).splitlines()
                     if x and not SKIP_FILE.match(x)]
            targets = sorted({(map_path(x) or ("UNMAPPED", ""))[0] for x in files})
            n += 1
            lines.append(f"- `{h}` {date} {author}: {subject}")
            lines.append(f"  - khepri targets: {', '.join(targets) if targets else '(none)'}")
        lines.insert(lines.index(f"## 2. Upstream harness commits since {ns.since}") + 1,
                     f"\n{n} non-automated commits.")

        # 3. Unmapped upstream files
        lines += ["", "## 3. Upstream harness files with no khepri counterpart", ""]
        lines += [f"- `{f}`" for f in unmapped]

    text = "\n".join(lines) + "\n"
    if ns.out:
        ns.out.parent.mkdir(parents=True, exist_ok=True)
        ns.out.write_text(text, encoding="utf-8")
        print(f"wrote {ns.out}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
