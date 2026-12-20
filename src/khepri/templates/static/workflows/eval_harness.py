# Optional adapter for agent runtimes with a run_workflow/message-agent API; `khepri eval-harness --agent-cmd` needs no runtime.
#
# A/B behavioural eval of an agent-harness change: Control (`base_ref`) vs Treatment (`head_ref`)
# on the golden scenarios in `khepri.core.eval_harness`. The runtime executes this file and injects
# `args` (dict), `agent(role=..., prompt=..., output_schema=...)`, `parallel(list_of_callables,
# max_concurrency=N)` and `finish(result)` (plus an optional `log(msg)`).
#
# Args (all optional):
#     base_ref="origin/main", head_ref="HEAD", pr_number=None, post=False, only=[], concurrency=4
from __future__ import annotations

from pathlib import Path

from khepri.config import load_config
from khepri.core.eval_harness import post_pr_comment, run_eval

REPO = Path.cwd().resolve()
CFG = load_config(REPO)
BASE_REF = str(args.get("base_ref", "origin/main"))
HEAD_REF = str(args.get("head_ref", "HEAD"))
PR_NUMBER = args.get("pr_number")
POST = bool(args.get("post", False))
ONLY = list(args.get("only") or [])
CONCURRENCY = max(1, int(args.get("concurrency", 4)))

_log = globals().get("log") or print


def runtime_agent(prompt: str, schema: dict, label: str) -> dict:
    # The only runtime-specific call: one isolated, tool-free agent answer per check.
    return agent(role=label, prompt=prompt, output_schema=schema)


def runtime_map(fn, items):
    return parallel([lambda it=it: fn(it) for it in items], max_concurrency=CONCURRENCY)


def main() -> None:
    result = run_eval(
        REPO, CFG, runtime_agent, base_ref=BASE_REF, head_ref=HEAD_REF, map_fn=runtime_map, only=ONLY or None
    )
    _log(result["report"])
    if POST and PR_NUMBER is not None:
        result["posted_url"] = post_pr_comment(REPO, int(PR_NUMBER), result["report"])
        _log(f"Posted A/B eval comment to PR #{PR_NUMBER}: {result['posted_url']}")
    finish(result)


main()
