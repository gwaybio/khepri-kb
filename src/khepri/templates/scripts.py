"""Parameterized git hook scripts and optional runtime-adapter workflow templates for Khepri-KB."""
from __future__ import annotations

from pathlib import Path

from khepri.config import KhepriConfig

WORKFLOWS_DIR = Path(__file__).parent / "static" / "workflows"


def render_new_worktree_sh(cfg: KhepriConfig) -> str:
    slug = cfg.project.slug
    bot_domain = cfg.project.bot_domain
    return f"""#!/usr/bin/env bash
# Create a git worktree for an agent with per-worktree commit identity and hooks installed.
#
#   scripts/new_worktree.sh <agent> <branch> [suffix] [--base <ref>]
#   scripts/new_worktree.sh --identity-only <agent> [worktree-path]
set -euo pipefail
unset GIT_DIR GIT_WORK_TREE GIT_COMMON_DIR
SCRIPT_DIR="$(cd "$(dirname "${{BASH_SOURCE[0]}}")" && pwd)"
HOOK_SRC="$SCRIPT_DIR/enforce_coauthor.sh"
PREPUSH_SRC="$SCRIPT_DIR/refuse_main_push.sh"

SLUG="{slug}"
BOT_DOMAIN="{bot_domain}"

die() {{ echo "new_worktree.sh: $*" >&2; exit 1; }}
valid_agent() {{ [[ "$1" =~ ^[a-z][a-z0-9_-]*$ ]] || die "agent handle must be lowercase (got '$1')"; }}
display_name() {{
  local a="$1"
  echo "$(tr '[:lower:]' '[:upper:]' <<<"${{a:0:1}}")${{a:1}} (${{SLUG}})"
}}

COMMON=$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null) \\
  || die "run this from inside the ${{SLUG}} repository"

set_identity() {{
  local wt="$1" agent="$2" name email
  name=$(display_name "$agent"); email="${{agent}}@${{BOT_DOMAIN}}"
  git --git-dir="$COMMON" config extensions.worktreeConfig true
  git -C "$wt" config --worktree user.name "$name"
  git -C "$wt" config --worktree user.email "$email"
  git -C "$wt" config --worktree push.default current
}}

install_hook() {{
  local src="$1" name="$2" marker="$3" chain="$4" dest="$COMMON/hooks/$2" tmp keep=""
  [[ -f "$src" ]] || die "hook source $src not found"
  mkdir -p "$COMMON/hooks"
  if cmp -s "$src" "$dest" 2>/dev/null; then chmod +x "$dest"; return 0; fi
  if [[ -f "$dest" ]] && ! grep -q "$marker" "$dest"; then
    [[ "$chain" == yes ]] || die "existing $name hook is not ${{SLUG}}'s; merge manually"
    [[ ! -e "$dest.local" ]] || die "$dest and $dest.local already exist; merge manually"
    keep="$dest.local"
  fi
  tmp="$(mktemp "$COMMON/hooks/.$name.XXXXXX")"
  cp "$src" "$tmp" && chmod +x "$tmp"
  [[ -z "$keep" ]] || mv "$dest" "$keep"
  mv -f "$tmp" "$dest"
  echo "installed $name hook -> $dest"
}}

install_hooks() {{
  install_hook "$HOOK_SRC" commit-msg "attribution check for the ${{SLUG}} bots" no
  install_hook "$PREPUSH_SRC" pre-push KHEPRI_ALLOW_MAIN_PUSH yes
  local pd
  pd=$(git --git-dir="$COMMON" config --local --get push.default 2>/dev/null || true)
  case "$pd" in
    upstream|tracking|matching)
      git --git-dir="$COMMON" config --local push.default current ;;
  esac
}}

report() {{
  echo "identity in $1:"
  echo "  author    $(git -C "$1" var GIT_AUTHOR_IDENT | sed -E 's/ [0-9]+ [-+][0-9]{{4}}$//')"
  echo "  committer $(git -C "$1" var GIT_COMMITTER_IDENT | sed -E 's/ [0-9]+ [-+][0-9]{{4}}$//')"
}}

if [[ "${{1:-}}" == "--identity-only" ]]; then
  [[ $# -ge 2 && $# -le 3 ]] || die "usage: new_worktree.sh --identity-only <agent> [worktree-path]"
  agent="$2"; valid_agent "$agent"
  wt="${{3:-$(git rev-parse --show-toplevel)}}"
  [[ -e "$wt/.git" ]] || die "$wt is not a git worktree"
  install_hooks
  set_identity "$wt" "$agent"
  report "$wt"
  exit 0
fi

base="origin/main"; args=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --base) [[ $# -ge 2 ]] || die "--base needs a ref"; base="$2"; shift 2 ;;
    -*) die "unknown option $1" ;;
    *) args+=("$1"); shift ;;
  esac
done
[[ ${{#args[@]}} -ge 2 && ${{#args[@]}} -le 3 ]] || die "usage: new_worktree.sh <agent> <branch> [suffix] [--base <ref>]"
agent="${{args[0]}}"; branch="${{args[1]}}"; suffix="${{args[2]:-}}"
valid_agent "$agent"
[[ "$branch" != "main" ]] || die "never create a worktree on main"

main_top=$(cd "$COMMON/.." && pwd)
path="$(dirname "$main_top")/$(basename "$main_top")-${{agent}}${{suffix:+-$suffix}}"
[[ ! -e "$path" ]] || die "$path already exists (remove it first)"

install_hooks
git --git-dir="$COMMON" fetch --quiet origin 2>/dev/null || true
git --git-dir="$COMMON" worktree add --no-track -b "$branch" "$path" "$base" >/dev/null
set_identity "$path" "$agent"
echo "worktree: $path (branch $branch from $base)"
report "$path"
"""


def render_enforce_coauthor_sh(cfg: KhepriConfig) -> str:
    slug = cfg.project.slug
    bot_domain = cfg.project.bot_domain
    pi_name = cfg.project.pi_name
    pi_email = cfg.project.pi_email
    return f"""#!/usr/bin/env bash
# commit-msg hook: attribution check for the {slug} bots.
# Installed into the shared hooks dir by scripts/new_worktree.sh.
set -u

MSG_FILE="$1"
SLUG="{slug}"
BOT_DOMAIN="{bot_domain}"
HUMAN_EMAIL="{pi_email}"
TRAILER="Co-authored-by: {pi_name} <${{HUMAN_EMAIL}}>"

# The agent runtime sets KHEPRI_AGENT=<handle> in each agent's environment (any runtime can);
# when set, the commit must be attributed to that agent.
PROFILE="$(tr '[:upper:]' '[:lower:]' <<<"${{KHEPRI_AGENT:-}}")"

name_of()  {{ sed -E 's/ <.*//' <<<"$1"; }}
email_of() {{ sed -E 's/^[^<]*<([^>]*)>.*/\\1/' <<<"$1"; }}

fail() {{
  {{
    echo ""
    echo "ERROR: $1"
    shift
    for line in "$@"; do echo "  $line"; done
    echo ""
    echo "Fix: scripts/new_worktree.sh --identity-only ${{PROFILE:-<agent>}}"
  }} >&2
  exit 1
}}

AUTHOR_IDENT=$(git var GIT_AUTHOR_IDENT 2>/dev/null) || fail "cannot determine commit author."
COMMITTER_IDENT=$(git var GIT_COMMITTER_IDENT 2>/dev/null) || fail "cannot determine committer."

A_NAME=$(name_of "$AUTHOR_IDENT");    A_EMAIL=$(email_of "$AUTHOR_IDENT")
C_NAME=$(name_of "$COMMITTER_IDENT"); C_EMAIL=$(email_of "$COMMITTER_IDENT")

# Human exemption when no agent profile is active
if [[ -z "$PROFILE" && "$A_EMAIL" == "$HUMAN_EMAIL" && "$C_EMAIL" == "$HUMAN_EMAIL" ]]; then
  exit 0
fi

bot_ok() {{
  local n="$1" e="$2"
  [[ "$n" =~ ^([A-Za-z][A-Za-z0-9_-]*)\\ \\(${{SLUG}}\\)$ ]] || return 1
  local first; first="$(tr '[:upper:]' '[:lower:]' <<<"${{BASH_REMATCH[1]}}")"
  [[ "$e" == "${{first}}@${{BOT_DOMAIN}}" ]]
}}

bot_ok "$A_NAME" "$A_EMAIL" || fail "commit author is not a ${{SLUG}} bot identity." \\
  "author: $A_NAME <$A_EMAIL>" \\
  "expected: <Name> (${{SLUG}}) <handle@${{BOT_DOMAIN}}>"
bot_ok "$C_NAME" "$C_EMAIL" || fail "committer is not a ${{SLUG}} bot identity." \\
  "committer: $C_NAME <$C_EMAIL>"

if [[ -n "$PROFILE" ]]; then
  EXPECT_EMAIL="${{PROFILE}}@${{BOT_DOMAIN}}"
  if [[ "$C_EMAIL" != "$EXPECT_EMAIL" ]]; then
    fail "commit would be attributed to the wrong agent." \\
      "profile expects: $EXPECT_EMAIL" \\
      "git committer:   $C_EMAIL"
  fi
fi

grep -qF "$TRAILER" "$MSG_FILE" || {{
  echo "" >&2
  echo "ERROR: missing Co-authored-by trailer." >&2
  echo "All bot commits must include:" >&2
  echo "  $TRAILER" >&2
  exit 1
}}
exit 0
"""


def render_refuse_main_push_sh(cfg: KhepriConfig) -> str:
    return f"""#!/usr/bin/env bash
# pre-push hook: refuse direct pushes to main touching agent harness or scientific governance.
# Those paths must reach main via a pull request reviewed by @{cfg.project.pi_github}.
# PI-approved override: KHEPRI_ALLOW_MAIN_PUSH=1 git push origin main
set -u
input="$(cat)"
HARNESS_RE='^(khepri\\.yaml$|AGENTS\\.md$|\\.agents/|\\.hermes/|DESIGN\\.md$|\\.github/CODEOWNERS$|claims/schema\\.json$|assertions/schema\\.json$|scientific-governance/(scientific-claim-rules|claim-validation-harness|approved-graph-snapshots)/)'
ZERO=0000000000000000000000000000000000000000
refused=()
while read -r local_ref local_sha remote_ref remote_sha; do
  [[ "${{remote_ref:-}}" == refs/heads/main ]] || continue
  if [[ "$local_sha" == "$ZERO" ]]; then refused+=("(delete) -> $remote_ref: deleting main"); continue; fi
  if [[ "$remote_sha" == "$ZERO" ]]; then continue; fi
  if ! touched="$(git diff --name-only --no-renames "$remote_sha" "$local_sha" 2>/dev/null)"; then
    refused+=("$local_ref -> $remote_ref: cannot compare with remote main (fetch first)"); continue
  fi
  hit="$(grep -E "$HARNESS_RE" <<<"$touched" | head -3 | tr '\\n' ' ')" || true
  [[ -n "$hit" ]] && refused+=("$local_ref -> $remote_ref: changes protected harness/governance: $hit")
done <<<"$input"

run_local() {{
  local l; l="$(dirname "$0")/pre-push.local"
  [[ -x "$l" ]] || return 0
  printf '%s\\n' "$input" | "$l" "$@"
}}

[[ ${{#refused[@]}} -eq 0 ]] && {{ run_local "$@"; exit $?; }}
if [[ "${{KHEPRI_ALLOW_MAIN_PUSH:-}}" == "1" ]]; then
  echo "pre-push: KHEPRI_ALLOW_MAIN_PUSH=1, allowing: ${{refused[*]}}" >&2
  run_local "$@"; exit $?
fi
{{
  echo ""
  echo "ERROR: this push would update main on '${{1:-origin}}': ${{refused[*]}}"
  echo ""
  echo "  Changes to khepri.yaml, AGENTS.md, .agents/, .hermes/, DESIGN.md, .github/CODEOWNERS,"
  echo "  claims/schema.json, assertions/schema.json, and scientific-governance/ must reach main via a pull request."
  echo "  Push your feature branch instead: git push origin <branch>:<branch>"
  echo "  PI-approved override: KHEPRI_ALLOW_MAIN_PUSH=1 git push origin main"
}} >&2
exit 1
"""


def render_sync_shared_checkout_sh(cfg: KhepriConfig) -> str:
    return f"""#!/usr/bin/env bash
# Fast-forward the shared {cfg.project.slug} checkout to origin/main if clean and on main.
set -euo pipefail
REPO_DIR="$(cd "$(dirname "${{BASH_SOURCE[0]}}")/.." && pwd)"
cd "$REPO_DIR"

branch="$(git branch --show-current)"
if [[ "$branch" != "main" ]]; then
  echo "sync_shared_checkout: skipping (on branch '$branch', not 'main')" >&2
  exit 0
fi

if [[ -n "$(git status --porcelain --untracked-files=no)" ]]; then
  echo "sync_shared_checkout: skipping (tracked modifications present)" >&2
  exit 0
fi

git fetch --quiet origin main
git merge --ff-only --quiet origin/main
"""


def render_claim_pipeline_workflow(cfg: KhepriConfig) -> str:
    """Render `scripts/workflows/claim_pipeline.py`, the optional multi-paper runtime adapter."""
    ext = cfg.agent("extractor")
    gnd = cfg.agent("grounder")
    ver = cfg.agent("verifier")
    cur = cfg.agent("curator")
    gb = cfg.agent("graph_builder")
    return f"""# Optional adapter for agent runtimes with a run_workflow/message-agent API; the khepri harness does not need it.
#
# Claim pipeline workflow for {cfg.project.slug} ({cfg.disease.short_name}). The runtime executes this file and injects
# `args` (dict), `agent(role=..., prompt=..., output_schema=...)`, `parallel(list_of_callables,
# max_concurrency=N)` and `finish(result)` (plus an optional `log(msg)`). Everything else goes
# through the runtime-agnostic `khepri queue` CLI, so each step can also be run by hand.
#
# Pipeline per paper (one fresh worker per stage):
#     {ext.name} (extract) -> {gnd.name} (ground) -> [{ver.name} (verify)] -> {cur.name} (curate)
#
# - Sliding worker pool: `concurrency` slots each pull the next ready paper as soon as they
#   finish, refilling a shared queue from `khepri queue list-ready`, up to `max_papers`.
# - Each paper runs inside try/except so one failure never stops the run.
# - Per-claim verifier routing: supported claims go on to {cur.name}; only contradicted or
#   unresolved claim IDs are held for human review.
# - Cited primary PMIDs returned by {ext.name} are deduplicated and queued as new
#   [{ext.tag}] issues (paywalled ones too unless `queue_oa_only=True`); transient
#   `queue-cited` errors (rate limits, network) are logged and the run continues.
# - Hard-stopped before {gb.name} / live graph writes. Run `khepri build-graph --apply`
#   after auditing accepted claims.
# - Non-dry runs append one record to logs/claim_pipeline_runs_log.jsonl.
#
# Args (all optional):
#     max_papers=10, concurrency=<project.default_concurrency>, oa_only=<project.oa_only>,
#     queue_oa_only=False, primary_only=False, auto_queue_cited=True,
#     max_new_issues_per_paper=20, include_verifier=<project.include_verifier>,
#     issues=[], dry_run=False, log_run=True
from __future__ import annotations

import json
import subprocess
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from khepri.config import load_config
from khepri.templates.harness import SKILLS_REL, skill_name

REPO = Path.cwd().resolve()
CFG = load_config(REPO)

EXTRACTOR = CFG.agent("extractor")
GROUNDER = CFG.agent("grounder")
VERIFIER = CFG.agent("verifier")
CURATOR = CFG.agent("curator")

MAX_PAPERS = int(args.get("max_papers", 10))
CONCURRENCY = max(1, int(args.get("concurrency", CFG.project.default_concurrency)))
OA_ONLY = bool(args.get("oa_only", CFG.project.oa_only))
QUEUE_OA_ONLY = bool(args.get("queue_oa_only", False))
PRIMARY_ONLY = bool(args.get("primary_only", False))
AUTO_QUEUE_CITED = bool(args.get("auto_queue_cited", True))
MAX_NEW_PER_PAPER = int(args.get("max_new_issues_per_paper", 20))
INCLUDE_VERIFIER = bool(args.get("include_verifier", CFG.project.include_verifier))
EXPLICIT_ISSUES = [int(x) for x in (args.get("issues") or [])]
DRY_RUN = bool(args.get("dry_run", False))
LOG_RUN = bool(args.get("log_run", True))

_log = globals().get("log") or print
_lock = threading.Lock()

EXTRACTOR_SCHEMA = {{
    "type": "object",
    "properties": {{
        "status": {{"type": "string", "enum": ["extracted", "blocked", "already_processed"]}},
        "pmid": {{"type": "string"}},
        "paper_citation": {{"type": "string"}},
        "pending_ids": {{"type": "array", "items": {{"type": "string"}}}},
        "cited_primary_pmids": {{"type": "array", "items": {{"type": "string"}}}},
        "worktree": {{"type": "string"}},
        "notes": {{"type": "string"}},
    }},
    "required": ["status", "pmid", "pending_ids"],
}}

GROUNDER_SCHEMA = {{
    "type": "object",
    "properties": {{
        "status": {{"type": "string", "enum": ["grounded", "blocked"]}},
        "grounded_ids": {{"type": "array", "items": {{"type": "string"}}}},
        "flagged_for_verification": {{"type": "array", "items": {{"type": "string"}}}},
        "worktree": {{"type": "string"}},
        "notes": {{"type": "string"}},
    }},
    "required": ["status", "grounded_ids"],
}}

VERIFIER_SCHEMA = {{
    "type": "object",
    "properties": {{
        "status": {{"type": "string", "enum": ["verified", "mixed", "contradicted", "skipped"]}},
        "supported_ids": {{"type": "array", "items": {{"type": "string"}}}},
        "contradicted_ids": {{"type": "array", "items": {{"type": "string"}}}},
        "unresolved_ids": {{"type": "array", "items": {{"type": "string"}}}},
        "notes": {{"type": "string"}},
    }},
    "required": ["status", "supported_ids", "contradicted_ids", "unresolved_ids"],
}}

CURATOR_SCHEMA = {{
    "type": "object",
    "properties": {{
        "status": {{"type": "string", "enum": ["curated", "blocked"]}},
        "accepted_ids": {{"type": "array", "items": {{"type": "string"}}}},
        "rejected_ids": {{"type": "array", "items": {{"type": "string"}}}},
        "held_ids": {{"type": "array", "items": {{"type": "string"}}}},
        "worktree": {{"type": "string"}},
        "notes": {{"type": "string"}},
    }},
    "required": ["status", "accepted_ids", "rejected_ids"],
}}


def brief(a) -> str:
    # Point a dispatched worker at the shared rules, its soul and its role skill.
    skill = SKILLS_REL / "role_skills" / a.handle / skill_name(CFG, a.role) / "SKILL.md"
    return (
        f"You are {{a.name}} ({{CFG.project.slug}}). Read AGENTS.md, .hermes/profiles/{{a.handle}}/SOUL.md "
        f"and {{skill}} (load its `references/` only when the skill points you to one)."
    )


def git_rev_parse(ref: str) -> str:
    res = subprocess.run(["git", "rev-parse", "--short", ref], cwd=REPO, capture_output=True, text=True, check=False)
    return res.stdout.strip() or "unknown"


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def run_queue_cli(*cli_args: str):
    cmd = ["uv", "run", "khepri", "queue", "--repo-root", str(REPO), *cli_args]
    res = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True, check=True)
    return json.loads(res.stdout)


def push_worktree(worktree: str, *extra: str) -> dict:
    return run_queue_cli("push-worktree", "--worktree", worktree, "--remove", *extra)


def process_one_paper(item: dict) -> dict:
    issue_num = item["issue_number"]
    pmid = item["pmid"]
    local_pdf = item.get("local_pdf")
    result = {{
        "issue_number": issue_num,
        "pmid": pmid,
        "title": item.get("title", ""),
        "stages": {{}},
        "cited_primary_pmids": [],
        "final_status": "unknown",
    }}
    try:
        # Stage 1: Extractor
        if local_pdf:
            fulltext = (
                f"A local full-text PDF is on disk: `{{local_pdf}}` (never commit it). If `pdftotext` yields "
                f"under 2000 characters it is a scan: OCR it and say so in `notes` so the verifier checks "
                f"quotes and numbers against the page images."
            )
        else:
            fulltext = "Fetch the full text (PMC, Europe PMC, or a verified Unpaywall OA PDF) with `uv run khepri fetch`."
        ext_res = agent(
            role=f"{{EXTRACTOR.name}} (Issue #{{issue_num}})",
            prompt=(
                f"{{brief(EXTRACTOR)}}\\n"
                f"Process issue #{{issue_num}} (PMID:{{pmid}}, paper_type={{item.get('paper_type', 'primary')}}) in an "
                f"isolated worktree created via "
                f"`scripts/new_worktree.sh {{EXTRACTOR.handle}} {{EXTRACTOR.handle}}/i{{issue_num}} i{{issue_num}}`. "
                f"Never edit {{REPO}} itself.\\n"
                f"{{fulltext}}\\n"
                f"Validate with `uv run khepri validate`, commit only your new claim files with the PI trailer "
                f"(do not edit `literature/processed.md`; the push step records it after rebasing), and return JSON. "
                f"Also return every cited primary PMID (verified via PubMed) in `cited_primary_pmids` so the "
                f"workflow can deduplicate and queue them. Do NOT open GitHub issues yourself."
            ),
            output_schema=EXTRACTOR_SCHEMA,
        )
        result["stages"]["extractor"] = ext_res
        result["cited_primary_pmids"] = list(ext_res.get("cited_primary_pmids") or [])
        if ext_res.get("status") != "extracted":
            result["final_status"] = f"extractor_{{ext_res.get('status', 'unknown')}}"
            return result
        pending_ids = list(ext_res.get("pending_ids") or [])
        if not pending_ids:
            result["final_status"] = "completed_catalogue_or_secondary_only"
            return result

        if not ext_res.get("worktree"):
            result["final_status"] = "extractor_no_worktree"
            return result
        push_worktree(
            ext_res["worktree"],
            "--record-paper", ext_res.get("paper_citation") or f"PMID:{{pmid}}",
            "--record-pmid", str(pmid),
            "--record-claim-count", str(len(pending_ids)),
            "--record-claim-ids", *pending_ids,
        )

        # Stage 2: Grounder
        gnd_res = agent(
            role=f"{{GROUNDER.name}} (Issue #{{issue_num}})",
            prompt=(
                f"{{brief(GROUNDER)}}\\n"
                f"Ground ONLY these primary pending claims {{pending_ids}} for issue #{{issue_num}} (PMID:{{pmid}}); "
                f"skip `source_tier: secondary` claims. Work in a new worktree "
                f"(`scripts/new_worktree.sh {{GROUNDER.handle}} {{GROUNDER.handle}}/i{{issue_num}} i{{issue_num}}`).\\n"
                f"Validate with `uv run khepri validate`, commit with PI trailer, and return JSON."
            ),
            output_schema=GROUNDER_SCHEMA,
        )
        result["stages"]["grounder"] = gnd_res
        if gnd_res.get("status") != "grounded":
            result["final_status"] = f"grounder_{{gnd_res.get('status', 'unknown')}}"
            return result
        if gnd_res.get("worktree"):
            push_worktree(gnd_res["worktree"])

        # Stage 3: Optional read-only Verifier, routed per claim
        grounded_ids = list(gnd_res.get("grounded_ids") or [])
        curate_ids = list(grounded_ids)
        held_ids: list[str] = []
        verified = False
        if INCLUDE_VERIFIER and grounded_ids:
            ver_res = agent(
                role=f"{{VERIFIER.name}} (Issue #{{issue_num}})",
                prompt=(
                    f"{{brief(VERIFIER)}} You are read-only: do NOT edit files or switch branches.\\n"
                    f"Audit grounded claims {{grounded_ids}} for issue #{{issue_num}} (PMID:{{pmid}})"
                    + (f" (local PDF for page checks: `{{local_pdf}}`)" if local_pdf else "")
                    + ".\\nPartition EVERY claim ID cleanly into `supported_ids`, `contradicted_ids`, and "
                    f"`unresolved_ids` (no overlap, no omissions). Supported claims proceed to {{CURATOR.name}}; "
                    f"only contradicted/unresolved claims are held for human review."
                ),
                output_schema=VERIFIER_SCHEMA,
            )
            result["stages"]["verifier"] = ver_res
            valid = set(grounded_ids)
            supported = [c for c in ver_res.get("supported_ids") or [] if c in valid]
            contradicted = [c for c in ver_res.get("contradicted_ids") or [] if c in valid]
            unresolved = [c for c in ver_res.get("unresolved_ids") or [] if c in valid]
            if ver_res.get("status") == "verified" and not (supported or contradicted or unresolved):
                supported = list(grounded_ids)
            supported_set = set(supported)
            held_ids = [c for c in grounded_ids if c not in supported_set]
            if held_ids:
                result["held_claim_ids"] = held_ids
            if not supported:
                result["final_status"] = f"verifier_{{ver_res.get('status', 'unknown')}}_held_for_review"
                return result
            curate_ids = supported
            verified = True

        # Stage 4: Curator (only clean / supported claims; held IDs stay in claims/pending/)
        note = ""
        if verified:
            note = (
                f"\\n{{VERIFIER.name}} verified these {{len(curate_ids)}} claim(s) as SUPPORTED: append a `verified` "
                f"event (agent `{{VERIFIER.handle}}`, the verification date) to each claim's `curation_history`."
            )
        if held_ids:
            note += f"\\nHOLD (do NOT touch; leave in `claims/pending/` for human review): {{held_ids}}."
        cur_res = agent(
            role=f"{{CURATOR.name}} (Issue #{{issue_num}})",
            prompt=(
                f"{{brief(CURATOR)}}\\n"
                f"Curate ONLY claims {{curate_ids}} for issue #{{issue_num}} (PMID:{{pmid}}) in a new worktree "
                f"(`scripts/new_worktree.sh {{CURATOR.handle}} {{CURATOR.handle}}/i{{issue_num}} i{{issue_num}}`); "
                f"skip `source_tier: secondary` claims.{{note}}\\n"
                f"Validate with `uv run khepri validate` (all PASS). Do NOT run `pytest` for claim-only "
                f"curation commits: CI runs the full test suite on `main`. Commit with PI trailer and return JSON."
            ),
            output_schema=CURATOR_SCHEMA,
        )
        result["stages"]["curator"] = cur_res
        if cur_res.get("status") == "curated":
            if cur_res.get("worktree"):
                push_worktree(cur_res["worktree"])
            result["final_status"] = "partial_curated_with_held" if held_ids else "completed_through_curator"
        else:
            result["final_status"] = f"curator_{{cur_res.get('status', 'unknown')}}"
        return result
    except Exception as exc:
        result["final_status"] = f"error:{{type(exc).__name__}}"
        result["error"] = str(exc)
        _log(f"ERROR on issue #{{issue_num}} (PMID:{{pmid}}): {{exc}}")
        return result


# Sliding worker pool state (shared across slots; guarded by _lock)
attempted_issues: set[int] = set()
pending_queue: list[dict] = []
all_results: list[dict] = []
queued_issues: list[dict] = []
dispatched = [0]


def refill_queue() -> None:
    # Fetch more ready issues into pending_queue, skipping attempted/queued ones.
    remaining = MAX_PAPERS - dispatched[0]
    if remaining <= 0:
        return
    batch = min(remaining, max(CONCURRENCY * 2, 20))
    list_args = ["list-ready", "--limit", str(len(attempted_issues) + len(pending_queue) + batch)]
    if not OA_ONLY:
        list_args.append("--include-non-oa")
    if PRIMARY_ONLY:
        list_args.append("--primary-only")
    if EXPLICIT_ISSUES:
        list_args.extend(["--issues", *[str(i) for i in EXPLICIT_ISSUES]])
    raw = None
    for attempt in range(2):
        try:
            raw = run_queue_cli(*list_args)
            break
        except Exception as exc:
            _log(f"WARNING: list-ready failed (attempt {{attempt + 1}}/2): {{exc}}")
    if not raw:
        return
    queued = {{c["issue_number"] for c in pending_queue}}
    fresh = [c for c in raw if c["issue_number"] not in attempted_issues and c["issue_number"] not in queued]
    pending_queue.extend(fresh[:remaining])


def pop_next_candidate():
    with _lock:
        if dispatched[0] >= MAX_PAPERS:
            return None
        if not pending_queue:
            refill_queue()
        if not pending_queue:
            return None
        item = pending_queue.pop(0)
        attempted_issues.add(item["issue_number"])
        dispatched[0] += 1
        return item


def maybe_auto_queue(r: dict) -> None:
    if not (AUTO_QUEUE_CITED and r.get("cited_primary_pmids")):
        return
    q_args = [
        "queue-cited",
        "--source-issue", str(r["issue_number"]),
        "--max-new", str(MAX_NEW_PER_PAPER),
        "--pmids", *[str(p) for p in r["cited_primary_pmids"]],
    ]
    if QUEUE_OA_ONLY:
        q_args.append("--oa-only")
    try:
        with _lock:
            q_res = run_queue_cli(*q_args)
            created = q_res.get("created", [])
            queued_issues.extend(created)
        _log(
            f"  Auto-queue from #{{r['issue_number']}}: {{len(created)}} new issues opened, "
            f"{{len(q_res.get('duplicates', []))}} duplicates skipped"
        )
    except Exception as exc:
        _log(f"  WARNING: auto-queue from #{{r['issue_number']}} failed (continuing): {{exc}}")


def worker_slot(slot: int) -> int:
    done = 0
    while True:
        item = pop_next_candidate()
        if item is None:
            _log(f"[slot {{slot + 1}}] queue exhausted or max_papers reached after {{done}} paper(s)")
            return done
        _log(f"[slot {{slot + 1}}] dispatching #{{item['issue_number']}} (PMID:{{item['pmid']}})")
        r = process_one_paper(item)
        with _lock:
            all_results.append(r)
        done += 1
        _log(f"[slot {{slot + 1}}] #{{r['issue_number']}} (PMID:{{r['pmid']}}): {{r['final_status']}}")
        maybe_auto_queue(r)


def main() -> None:
    run_id = f"{{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}}_{{uuid.uuid4().hex[:6]}}"
    started_at = utc_now()
    subprocess.run(["git", "fetch", "origin", "main"], cwd=REPO, capture_output=True, text=True, check=False)
    start_sha = git_rev_parse("origin/main")
    _log(
        f"Claim pipeline (sliding pool): max_papers={{MAX_PAPERS}}, concurrency={{CONCURRENCY}}, "
        f"oa_only={{OA_ONLY}}, queue_oa_only={{QUEUE_OA_ONLY}}, dry_run={{DRY_RUN}}"
    )

    if DRY_RUN:
        while True:
            item = pop_next_candidate()
            if item is None:
                break
            all_results.append({{"issue_number": item["issue_number"], "pmid": item["pmid"], "final_status": "dry_run"}})
    else:
        slots = min(CONCURRENCY, MAX_PAPERS)
        parallel([lambda i=i: worker_slot(i) for i in range(slots)], max_concurrency=slots)

    subprocess.run(["git", "fetch", "origin", "main"], cwd=REPO, capture_output=True, text=True, check=False)
    stages = [r.get("stages", {{}}).get("curator") or {{}} for r in all_results]
    done_ok = ("completed_through_curator", "completed_catalogue_or_secondary_only", "dry_run")
    summary = {{
        "run_id": run_id,
        "started_at": started_at,
        "finished_at": utc_now(),
        "start_sha": start_sha,
        "end_sha": git_rev_parse("origin/main"),
        "args": {{
            "max_papers": MAX_PAPERS,
            "concurrency": CONCURRENCY,
            "oa_only": OA_ONLY,
            "queue_oa_only": QUEUE_OA_ONLY,
            "primary_only": PRIMARY_ONLY,
            "auto_queue_cited": AUTO_QUEUE_CITED,
            "max_new_issues_per_paper": MAX_NEW_PER_PAPER,
            "include_verifier": INCLUDE_VERIFIER,
            "issues": EXPLICIT_ISSUES,
            "dry_run": DRY_RUN,
        }},
        "papers_attempted": len(all_results),
        "completed_through_curator": sum(1 for r in all_results if r["final_status"] == "completed_through_curator"),
        "accepted_ids": [c for s in stages for c in s.get("accepted_ids", [])],
        "rejected_ids": [c for s in stages for c in s.get("rejected_ids", [])],
        "new_issues_queued": len(queued_issues),
        "queued_issues": queued_issues,
        "held_or_blocked": [
            {{
                "issue_number": r["issue_number"],
                "pmid": r["pmid"],
                "final_status": r["final_status"],
                **({{"held_claim_ids": r["held_claim_ids"]}} if r.get("held_claim_ids") else {{}}),
            }}
            for r in all_results
            if r["final_status"] not in done_ok
        ],
        "results": all_results,
    }}

    if LOG_RUN and not DRY_RUN:
        with tempfile.NamedTemporaryFile("w", suffix=".json", encoding="utf-8", delete=False) as tf:
            json.dump(summary, tf, indent=2)
            rec_path = tf.name
        try:
            summary["run_log"] = run_queue_cli("log-run", "--record-file", rec_path, "--commit-push")
        except Exception as exc:
            summary["run_log"] = {{"error": str(exc)}}
            _log(f"WARNING: run log push failed: {{exc}}")
        finally:
            Path(rec_path).unlink(missing_ok=True)

    finish(summary)


main()
"""


def render_eval_harness_workflow(cfg: KhepriConfig) -> str:
    """Render `scripts/workflows/eval_harness.py`, the optional runtime adapter for the A/B eval.

    The adapter reads names and paths from `khepri.yaml` at run time, so it is static.
    """
    del cfg
    return (WORKFLOWS_DIR / "eval_harness.py").read_text(encoding="utf-8")
