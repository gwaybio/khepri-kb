# Triage of automated PR review comments (PR-Agent, CodeRabbit and similar)

Plan before acting when asked to review them; act only when told.

## Collect (three endpoints, each holds different things)

- Inline comments: `gh api repos/<owner>/<repo>/pulls/<N>/comments --paginate`.
- Review bodies: `gh api repos/<owner>/<repo>/pulls/<N>/reviews --paginate`. The older reviews can hold "outside diff" and nitpick items that are not threads; later reviews often only repeat the inline ones.
- Thread state: GraphQL `pullRequest(number:N){reviewThreads(first:100){nodes{isResolved isOutdated comments(first:1){nodes{databaseId path line}}}}}`. Join to the inline comments by `databaseId`.
- Save the JSON to a scratch directory and parse it there; strip `<details>`, `<picture>` and HTML comments before reading.

## Classify every thread

1. `isResolved`: done.
2. `isOutdated` but unresolved: the diff moved, not necessarily the problem. Grep the file at HEAD for the flagged text; only then call it fixed.
3. Live: open the file at the cited line, quote the current text next to the comment, and decide: real bug, already true, wrong, or needs a human decision.

Check a claim the reviewer makes against the code before agreeing (does the validator really reject it, does the script really take that flag). Many findings sit in text carried over from older files, not in the change under review: say so, because it changes whether the PR should wait.

## Plan shape

Group by who fixes it, not by file: code bugs (each needs a test), safety, spec questions for {{curator.name}}, wording for {{orchestrator.name}}, mechanical doc fixes, and decisions for {{pi_name}}. Recommend merge-now plus a follow-up PR when nothing is worse than main. Close out by replying on each thread with the commit and resolving it.

## Pitfalls

- A free-tier reviewer may stop after a rate limit ("Review limit reached"); it will not re-review, so threads must be resolved by hand.
- A number in the request ("merge 163") may be an issue, not the PR; resolve it with `gh pr view` and `gh issue view` before acting and say which you took it to be.
