# Advanced Git Workflows

## Renaming directories across a whole repo
Copy target names verbatim from the issue/spec — an implementer-chosen name that differs from the spec splits CI/CODEOWNERS from the docs.

1. **`git mv` nesting trap** — in a chain, a previous `git mv` can create a directory that makes a later `dst` exist, turning the rename into a move-inside. After every `git mv` of a directory, run `git status --short` and verify the renamed paths are at the correct depth (extra nesting, e.g. `new-name/old-name/file`, is the failure signal). Fix: `git rm -f path/to/wrong-file`, `cp` and `git add` the file at the correct path; git detects the rename by similarity at commit time.
2. **Python `Path()` constants are not caught by text substitution** — paths built programmatically (`REPO_ROOT / "old" / "specs" / "x.yaml"`) are missed. After substitution, grep for each old segment inside `Path(` constructions: `grep -rn 'Path.*["\x27]old' . --include='*.py'`
3. **`.pre-commit-config.yaml` entries need separate updates** — `entry:` lines use the same path strings as CI YAML; often missed: `grep -n 'old-path' .pre-commit-config.yaml`
4. **Never `git add -A` a rename** — it stages stray copies and unrelated files. Stage explicit paths, then check `git diff --cached --name-status` for duplicate basenames: `git ls-files | awk -F/ '{print $NF}' | sort | uniq -d`
5. **Verify completeness mechanically** — (a) `git grep -nE 'old-a|old-b'` over the whole repo including `.hermes/`, `docs/`, code comments; (b) extract every `new-root/...` path mentioned anywhere with `git grep -oh` and `test -e` each one; (c) `yaml.safe_load` every workflow/config you touched.
6. **Rebase conflict `UD <old path>`** — diff main's change against your renamed copy; if your version already contains it, `git rm` the old path and `rebase --continue`. Compute the base from the ORIGINAL branch tip (`git merge-base <old-tip> origin/main`), not `HEAD` (which mid-rebase points at rewritten history).
7. **Rebasing a substitution-only commit** — where your commit is a pure path substitution (prove it: apply the substitution to the parent version and compare), resolve a conflict by taking main's file and re-applying the substitution; do not hand-merge.

## Feature branch contaminated by another agent's commits
Symptom: `gh pr view` shows `CONFLICTING`, and `git rebase origin/main` conflicts in files your branch never touched: another agent's commits landed on your branch.

```bash
git log --oneline origin/main..HEAD   # every commit on your branch
for c in <yoursha1> <yoursha2>; do git show --name-only --format='' $c; done | sort -u
for c in <foreignsha1>; do git show --name-only --format='' $c; done | sort -u
```
If the file sets are disjoint, drop the foreign commits:
```bash
GIT_SEQUENCE_EDITOR="sed -i '/<foreignsha1>/d'" git rebase -i origin/main
```
Verify: `git log --oneline origin/main..HEAD` shows only your commits, tests pass, `gh pr view <pr> --json mergeable,mergeStateStatus` reports `MERGEABLE` / `CLEAN`. Force-push with `--force-with-lease`.

If the file sets are NOT disjoint, stop and message {{orchestrator.name}} — a scripted drop would lose their edits.

Stale-stash trap: if your fix was already committed and pushed, do NOT `git stash pop` a leftover WIP stash — it recreates the same diff as a conflict. Confirm the fix is in HEAD first.

## Auditing uncommitted work in the shared checkout
Classify each staged path by comparing `git rev-parse :<path>` with `git rev-parse origin/main:<path>` (identical / differs / absent), read author fields inside the files and file mtimes for provenance, and compare unstaged or untracked files with the agents' worktree copies by `git hash-object`. For differing files diff the JSON keys to see whether main is newer (superseded) or the only copy. Report "only copy, preserve via a PR from a worktree" separately from "already on main, safe to discard", and note files still being written (recent mtime). Never commit, reset, or stash in the shared checkout — read only.

## After main's history is rewritten (new SHAs)
Re-base each open branch with `git rebase --onto origin/main <old main tip the branch was cut from> <branch>` and push with `--force-with-lease=<branch>:<old branch sha>`; never merge main into it (that drags the old and new histories together). Prove the PR scope with `git diff --name-only origin/main...<branch>` and state the file list on the PR.

## Closing a PR branch after squash merge
`gh pr merge --delete-branch` removes a worktree and force-deletes the local branch: compare `git rev-parse <branch>` with `headRefOid` first, confirm `state` is `MERGED` before deleting the remote branch, and repeat the comparison right before `git branch -D`. A squash merge leaves your commits outside main so `-d` refuses; once merged and the tip equals `headRefOid`, `git branch -D`.

A follow-up pushed to a PR branch after the squash merge is NOT on main: check `git merge-base --is-ancestor <sha> origin/main` and diff content; carry it in a new PR from fresh `origin/main` (cherry-pick -n).

## Seed Cypher patterns
1. The builder splits on every `;`, comments included, so a semicolon in a `//` comment breaks the statement (add a test that rejects it).
2. `MERGE`/`SET` never drop a stored property: removing a property from a seed needs an explicit `MATCH ... REMOVE`; check the live data read-only for the old value.
3. Key a seed edge the way the builder merges summary edges (`result_polarity` in the MERGE key, descriptive properties in `SET`), and a node on its `id`, or the build creates a duplicate.
4. A test over the seed text must count every statement mentioning the relationship type against the statements its extractor validated.
5. Run any seed change in ONE explicit transaction, read, then roll back (`uv run khepri build-graph` without `--apply` does this); assert counts before and after. Trace the object you care about after each file to find which file creates it (the assumed source is not necessarily the creator).

## Stacking a PR on another open PR
Branch from its head, target its branch so the diff shows only your change, and say in the body not to merge before the base and before any data fix the new rule exposes. Once the base lands: merge `origin/main` (no rebase) into your branch.

A validator rule whose data fix lives in another open PR: report the corpus result in BOTH states by running the validator over main (a) and main merged with the fix branch in a scratch detached worktree (b). Write corpus tests that hold in both states (set inclusion against a closed list of known ids, not equality) and run the whole suite in both states before pushing.

## Shared PR branch with another agent
Branch from the remote one with its upstream set (`git worktree add -b <local> <path> origin/<branch>`, then `git branch --set-upstream-to=origin/<branch>`), merge `origin/main` (no rebase), push with `git push origin HEAD:<branch>`. Check `git log HEAD..origin/<branch>` just before pushing — the owner may have pushed meanwhile.
