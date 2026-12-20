# Hook installers and main-push guards

## Installer rules (script that installs hooks into the shared hooks dir)
- **Check `core.hooksPath` first.** Git runs hooks from it when set, not from `<common-dir>/hooks`, so a guard installed in the default dir is silently inactive. Accept only a value that resolves (relative to the main worktree, `~` expanded, `pwd -P`) to the shared hooks dir; otherwise die before creating anything, naming the value and `git config --show-origin core.hooksPath`. Reject rather than install into the effective dir: that dir may be tracked or shared.
- **Never overwrite a hook that is not yours.** Recognise your own by a marker string inside the file. A differing foreign `pre-push` becomes `pre-push.local`, and your hook runs it after its own check, passing the same arguments and the same refs on stdin (read stdin once into a variable and replay it). If `.local` already exists, or the foreign hook is a `commit-msg` (not chained), die and ask for a manual merge. Your own older versions are replaced silently. A single `.replaced` archive is wrong: a later replacement overwrites a different active hook unpreserved.
- **Order work so a failure leaves nothing half-done.** Install hooks and fix shared config BEFORE creating the branch/worktree; after the worktree exists, set a `trap ... EXIT` that removes the worktree and `branch -D`s it unless a `created=0` flag was set at the very end. The same command then reruns cleanly.
- **Atomic copy:** stage to `mktemp` in the hooks dir, `chmod +x`, then `mv -f`. Run the chain as `if ! { cp && chmod; }; then rm -f tmp; die; fi`: a failing non-final member of an `&&` list does not trigger `set -e`. If you move a foreign hook aside first, restore it when the final `mv` fails.
- Test failures with PATH shims (`cp`, `mv`, `git` wrappers that fail on a matching argument and `exec` the real binary otherwise). Assert exit status, hook untouched, no `.XXXXXX` temp files, no worktree or branch left, and that a rerun succeeds.

## Testing a multi-ref guard
git hands the hook refs already on the remote in advertised (alphabetical) order and new refs after them. To prove the hook inspects every ref, create the allowed ref on the remote first, then push it together with `HEAD:main`, and run the test against a mutant that `break`s after the first ref. Never claim a test catches a mutant before running it.

## Designing a path-scoped main-push policy
1. Measure first: list first-parent commits on main for the window, ask `gh api repos/{{github_repo}}/commits/<sha>/pulls` for each (empty = direct push), classify each by changed paths (`git diff-tree --no-commit-id --name-only -r -m --first-parent`). Report which past pushes each tier would have held.
2. Client hook: per `refs/heads/main` ref line on stdin, diff `remote_sha..local_sha` per commit AND net; fall back to merge-base when the remote sha is not local; refuse deletes and forced updates; read the policy file from `remote_sha` so a push cannot loosen its own rules.
3. Server detector: a job in the workflow that already runs on push to main; a commit counts as reviewed only when a merged PR's `merge_commit_sha` equals it (the `commits/<sha>/pulls` endpoint also matches PRs opened later). Fail loudly with commit, author, files and the revert recipe. It cannot see client env vars (e.g. `KHEPRI_ALLOW_MAIN_PUSH`), so use a commit trailer for an approval record.
4. Check what GitHub offers before recommending: `gh api repos/{{github_repo}}/rulesets`, `.../branches/main/protection`. Push rulesets with file-path restriction are documented for Team/Enterprise private/internal repositories; mark availability UNVERIFIED unless a ruleset was actually created. Branch rulesets cannot scope by path, and when all agents share one token a bypass list lets every agent through.
5. List bypasses per layer: `--no-verify`, other clones, `core.hooksPath`, API/web edits, spoofable author metadata.

## Commit-hook and worktree-script design lessons
- The commit-msg hook (`scripts/enforce_coauthor.sh`) reads identity with `git var GIT_AUTHOR_IDENT`, not `git config user.email` (which ignores env vars). To stop mis-attribution it should also tie the COMMITTER to the running agent, and exempt only commits where no agent profile is present.
- Keep validation patterns in the hook and in the creating script (`scripts/new_worktree.sh`) identical (for example the agent-name character set): a name the script accepts but the hook rejects locks the agent out.
- A setup script copies the hook from beside itself (`$(dirname "${BASH_SOURCE[0]}")`), not from the target worktree or the `--base` revision, and starts with `unset GIT_DIR GIT_WORK_TREE GIT_COMMON_DIR` because `git -C` does not override an inherited `GIT_DIR`.
- Install hooks into `$(git rev-parse --git-common-dir)/hooks` (shared by every worktree); a bare `.git/hooks` path fails in a linked worktree where `.git` is a file.
- A refused commit must print what git would have used and the one command that fixes it.
- The merge commit also passes through the commit-msg hook: merge with the trailer (`git merge origin/main -m $'Merge origin/main\n\n{{coauthor_trailer}}'`).
