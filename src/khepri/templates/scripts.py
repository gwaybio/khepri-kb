"""Parameterized git hook scripts and Antigravity workflow templates for Khepri-KB."""
from __future__ import annotations

from khepri.config import KhepriConfig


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
HARNESS_RE='^(khepri\\.yaml$|AGENTS\\.md$|\\.agents/|\\.hermes/|DESIGN\\.md$|\\.github/CODEOWNERS$|claims/schema\\.json$|scientific-governance/(scientific-claim-rules|claim-validation-harness|approved-graph-snapshots)/)'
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
  echo "  claims/schema.json, and scientific-governance/ must reach main via a pull request."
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
    ext = cfg.agent("extractor")
    gnd = cfg.agent("grounder")
    ver = cfg.agent("verifier")
    cur = cfg.agent("curator")
    gb = cfg.agent("graph_builder")
    return f"""\"\"\"Antigravity `run_workflow` claim pipeline for {cfg.project.slug} ({cfg.disease.short_name}).

Pipeline per paper:
    {ext.name} (extract) -> {gnd.name} (ground) -> [{ver.name} (verify)] -> {cur.name} (curate)

Note: Hard-stopped before {gb.name} / live Neo4j graph writes by default.
Run `khepri build-graph --apply` after auditing accepted claims.

Verifier outputs structured `supported_ids`, `contradicted_ids`, and `unresolved_ids`
so clean sibling claims proceed to {cur.name} without being blocked by a single
contradicted claim.
\"\"\"
from __future__ import annotations

import json
import uuid
from pathlib import Path

from khepri.config import load_config
from khepri.templates.harness import SKILLS_REL, skill_name

REPO = Path.cwd().resolve()
CFG = load_config(REPO)

EXTRACTOR = CFG.agent("extractor")
GROUNDER = CFG.agent("grounder")
VERIFIER = CFG.agent("verifier")
CURATOR = CFG.agent("curator")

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


def run_single_paper(item: dict) -> dict:
    issue_num = item["issue_number"]
    pmid = item["pmid"]
    include_verifier = bool(args.get("include_verifier", CFG.project.include_verifier))

    # Stage 1: Extractor
    ext_res = agent(
        role=f"{{EXTRACTOR.name}} (Issue #{{issue_num}})",
        prompt=(
            f"{{brief(EXTRACTOR)}}\\n"
            f"Process issue #{{issue_num}} (PMID:{{pmid}}) in an isolated worktree created via "
            f"`scripts/new_worktree.sh {{EXTRACTOR.handle}} {{EXTRACTOR.handle}}/i{{issue_num}} i{{issue_num}}`.\\n"
            f"Validate with `uv run khepri validate`, commit with PI trailer, and return JSON."
        ),
        output_schema=EXTRACTOR_SCHEMA,
    )
    if ext_res.get("status") != "extracted" or not ext_res.get("pending_ids"):
        return {{"issue_number": issue_num, "pmid": pmid, "stage": "extractor", "result": ext_res}}

    call_tool(
        "run_command",
        CommandLine=(
            f"uv run khepri queue push-worktree --worktree {{ext_res['worktree']}} --remove "
            f"--record-paper {{json.dumps(ext_res.get('paper_citation', f'PMID:{{pmid}}'))}} "
            f"--record-pmid {{pmid}} --record-claim-count {{len(ext_res['pending_ids'])}}"
        ),
        WaitMsBeforeAsync=10000,
        toolSummary=f"Push {{EXTRACTOR.name}} worktree for #{{issue_num}}",
    )

    # Stage 2: Grounder
    gnd_res = agent(
        role=f"{{GROUNDER.name}} (Issue #{{issue_num}})",
        prompt=(
            f"{{brief(GROUNDER)}}\\n"
            f"Ground pending claims {{ext_res['pending_ids']}} for issue #{{issue_num}} (PMID:{{pmid}}) "
            f"in a new worktree (`scripts/new_worktree.sh {{GROUNDER.handle}} {{GROUNDER.handle}}/i{{issue_num}} i{{issue_num}}`).\\n"
            f"Validate with `uv run khepri validate`, commit with PI trailer, and return JSON."
        ),
        output_schema=GROUNDER_SCHEMA,
    )
    if gnd_res.get("status") != "grounded":
        return {{"issue_number": issue_num, "pmid": pmid, "stage": "grounder", "result": gnd_res}}

    call_tool(
        "run_command",
        CommandLine=f"uv run khepri queue push-worktree --worktree {{gnd_res['worktree']}} --remove",
        WaitMsBeforeAsync=10000,
        toolSummary=f"Push {{GROUNDER.name}} worktree for #{{issue_num}}",
    )

    # Stage 3: Optional read-only Verifier
    curate_ids = list(gnd_res["grounded_ids"])
    held_ids: list[str] = []
    if include_verifier:
        ver_res = agent(
            role=f"{{VERIFIER.name}} (Issue #{{issue_num}})",
            prompt=(
                f"{{brief(VERIFIER)}} You are read-only.\\n"
                f"Audit grounded claims {{gnd_res['grounded_ids']}} for issue #{{issue_num}} (PMID:{{pmid}}).\\n"
                f"Partition claim IDs into `supported_ids`, `contradicted_ids`, and `unresolved_ids`."
            ),
            output_schema=VERIFIER_SCHEMA,
        )
        curate_ids = list(ver_res.get("supported_ids") or [])
        held_ids = list(ver_res.get("contradicted_ids") or []) + list(ver_res.get("unresolved_ids") or [])
        if not curate_ids:
            return {{
                "issue_number": issue_num,
                "pmid": pmid,
                "stage": "verifier_held",
                "held_ids": held_ids,
                "result": ver_res,
            }}

    # Stage 4: Curator (only clean / supported claims proceed; contradicted/unresolved remain held)
    cur_res = agent(
        role=f"{{CURATOR.name}} (Issue #{{issue_num}})",
        prompt=(
            f"{{brief(CURATOR)}}\\n"
            f"Curate claims {{curate_ids}} for issue #{{issue_num}} (PMID:{{pmid}}) in a new worktree "
            f"(`scripts/new_worktree.sh {{CURATOR.handle}} {{CURATOR.handle}}/i{{issue_num}} i{{issue_num}}`).\\n"
            f"Leave any held IDs ({{held_ids}}) untouched for human review. Validate and commit."
        ),
        output_schema=CURATOR_SCHEMA,
    )
    if cur_res.get("status") == "curated" and cur_res.get("worktree"):
        call_tool(
            "run_command",
            CommandLine=f"uv run khepri queue push-worktree --worktree {{cur_res['worktree']}} --remove",
            WaitMsBeforeAsync=10000,
            toolSummary=f"Push {{CURATOR.name}} worktree for #{{issue_num}}",
        )
    return {{
        "issue_number": issue_num,
        "pmid": pmid,
        "stage": "completed_through_curator",
        "accepted_ids": cur_res.get("accepted_ids", []),
        "rejected_ids": cur_res.get("rejected_ids", []),
        "held_ids": held_ids + cur_res.get("held_ids", []),
    }}


def main() -> None:
    max_papers = int(args.get("max_papers", 10))
    concurrency = int(args.get("concurrency", CFG.project.default_concurrency))
    oa_only = bool(args.get("oa_only", CFG.project.oa_only))
    explicit_issues = args.get("issues") or []

    cmd = ["uv", "run", "khepri", "queue", "list-ready", "--limit", str(max_papers)]
    if not oa_only:
        cmd.append("--include-non-oa")
    if explicit_issues:
        cmd.append("--issues")
        cmd.extend(str(i) for i in explicit_issues)

    listed = call_tool(
        "run_command",
        CommandLine=" ".join(cmd),
        WaitMsBeforeAsync=10000,
        toolSummary="List ready paper issues",
    )
    items = json.loads(listed["output"])
    run_id = uuid.uuid4().hex[:10]
    results = parallel(
        [lambda it=it: run_single_paper(it) for it in items],
        max_concurrency=concurrency,
    )
    finish(
        {{
            "run_id": run_id,
            "papers_attempted": len(items),
            "results": results,
        }}
    )


main()
"""
