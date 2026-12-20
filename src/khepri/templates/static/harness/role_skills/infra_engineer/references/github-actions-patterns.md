# GitHub Actions Patterns

## Per-job concurrency groups
A shared top-level `concurrency: group: ci-${{ github.ref }}` with `cancel-in-progress: true` cancels ALL jobs on a new push. If one job is fast (~30s) and another is slow (~90s — e.g. a Docker image pull), rapid pushes always cancel the slow job. Fix: **remove the top-level concurrency block** and add per-job `concurrency:` under each job's `runs-on:`:

```yaml
jobs:
  validate:
    runs-on: ubuntu-latest
    concurrency:
      group: ci-validate-${{ github.ref }}
      cancel-in-progress: true

  graph-health:
    runs-on: ubuntu-latest
    concurrency:
      group: ci-graph-${{ github.ref }}
      cancel-in-progress: true
```

## Caching a Docker image across runs
Pulling fresh each run adds ~60–120s. Cache as a tar file, right after the step that sets the image tag in `$GITHUB_ENV`; the version in the cache key invalidates it on a bump:

```yaml
- uses: actions/cache@v4
  with:
    path: /tmp/neo4j-image.tar
    key: neo4j-${{ env.NEO4J_VERSION }}-community
- run: |
    if [ -f /tmp/neo4j-image.tar ]; then docker load -i /tmp/neo4j-image.tar
    else docker pull neo4j:${{ env.NEO4J_VERSION }}-community
         docker save neo4j:${{ env.NEO4J_VERSION }}-community -o /tmp/neo4j-image.tar; fi
```

## Permissions for jobs that commit and push
Default `GITHUB_TOKEN` is read-only; `git push` returns 403 without job-level `permissions: contents: write` (overrides the repo default, no Settings change needed). The commit step must set git identity explicitly; the checkout action does not.

For cron/schedule workflows, trigger a dispatch run after the fix:
```bash
gh workflow run <workflow>.yml --repo {{github_repo}} --ref main
gh run list --repo {{github_repo}} --workflow <workflow>.yml --limit 3
gh run watch <run-id> --repo {{github_repo}} --exit-status
```

## Webhook notifications
Use `env:` to resolve GHA expressions before they hit shell quoting:
```yaml
- if: failure()
  env:
    WEBHOOK: ${{ secrets.WEBHOOK_URL }}
    RUN_URL: ${{ github.server_url }}/${{ github.repository }}/actions/runs/${{ github.run_id }}
  run: |
    curl -s -X POST "$WEBHOOK" -H 'Content-Type: application/json' \
      -d "{\"content\": \"CI failed\\nRun: ${RUN_URL}\"}"
```
Skip dependabot PRs with `if: github.actor != 'dependabot[bot]'`. Keep messages short: what failed + one URL.

## Dependabot PR review
1. `gh pr diff <N> --repo {{github_repo}}` — accept if only version-pin changes.
2. Check which events the workflows trigger on before reading "no checks reported" on the branch as a failure.
3. `gh pr merge <N> --squash --subject "ci: bump <actions> vX→vY"`, then watch the post-merge run with `gh run watch <id> --exit-status`.

## PR review when gh credentials = required approver
When `gh pr create` runs under the CODEOWNERS approver's credentials, GitHub blocks self-approval. With no branch protection requiring a review (`gh api repos/{{github_repo}}/branches/main/protection` returns 404), {{pi_name}} can merge directly from the UI. Governance and fast-path files can share a PR: {{pi_name}} reviews the whole diff.

## Retroactively editing a comment
`gh issue edit` only edits the issue body. To patch a posted comment:
```bash
gh api repos/{{github_repo}}/issues/comments/<id> -X PATCH -f body="...clean body..."
```

## Merging a PR that conflicts with main
When `gh pr merge` says "merge commit cannot be cleanly created": in your worktree, `git stash`, `git rebase origin/main` and resolve one conflict at a time (`uv.lock`: `git checkout --theirs uv.lock && git add uv.lock`; `pyproject.toml`: keep both sides' dep additions, then `uv lock`; `GIT_EDITOR=true git rebase --continue`), `git push origin <branch> --force-with-lease`, retry the merge.

## GitHub data in scripts: always paginate
`gh issue list --limit N` is a cap, not a page size: past N it silently truncates. For anything that must be complete:
```bash
gh api --paginate 'repos/{{github_repo}}/issues?labels=<l>&state=all&per_page=100' \
  --jq '.[] | select(.pull_request|not) | {...}'
```
The issues endpoint also returns PRs — filter them out. Let any fetch failure raise so a partial import is never published as complete.

Issue-form issues store fields in the body as `### Label\n\nvalue` (blank optional fields render `_No response_`); parse that layout as well as inline `KEY:value` text, and test against the real template, not a hand-written sample.
