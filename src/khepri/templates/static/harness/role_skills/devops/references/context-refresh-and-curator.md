# If you run the swarm on Hermes: memory, the Curator and scheduled jobs

Goal: each agent's starting context is fresh, current, and tells it where to look things up, so no agent burns context catching up.

## What each mechanism really does

| Mechanism | Works on | Model? | Reaches the repo's role skills? |
|---|---|---|---|
| Hermes Curator | one profile's agent-created skills | only with consolidation on | No: skills in `skills.external_dirs` are read-only to it |
| `session_search`, `git log`, `logs/claim_pipeline_runs_log.jsonl` | history | n/a | n/a |

Neither the Curator nor a stats script corrects notes against ground truth, shrinks a running session, or tells agents where to look. Do not call either "dreaming" (offline review of transcripts that corrects memory notes, keeps the always-loaded layer small, and builds an index): it is not built. Cite sources when asked; do not assert it from memory.

## Memory (Hermes built-in)

- Two files per profile in `<profile>/memories/`: `MEMORY.md` (agent notes) and `USER.md` (user profile), each with a char limit.
  Both are copied into the system prompt once at session start; mid-session writes show only in the next session. Entries are separated by `§`.
- The model writes them through the `memory` tool (add / patch / remove); a full store refuses and the model must make room.
  Judgment is the model's, so the file drifts: it accumulates defaults, stale issue numbers and false claims about Hermes.
- Per profile, never shared. Anything already in `SOUL.md` or `AGENTS.md` should not be in memory.
- What the PI can steer: `memory.write_approval: true` (stage saves; `/memory pending`, `approve`), `memory_char_limit` / `user_char_limit`, editing the file directly, or telling the agent to remember or forget.
- Small models sometimes say "saved" without calling the tool; check the file.
- `session_search` is the unlimited second store (SQLite FTS) and is not in the prompt.
- Which files load: `SOUL.md` always, MEMORY/USER snapshots, `AGENTS.md` from the working directory (one project context file per session), skills only on `skill_view`. A profile whose `terminal.cwd` is not the repository loads no `AGENTS.md`.

## Curator facts

- Trigger is idle time (`min_idle_hours`) plus `interval_hours` (default 7 days, floor 1h), not workload.
  A "run when enough work built up" rule needs a gate script in front of `hermes curator run`.
- Cost scales with the skill text the pass reads; read `logs/curator/<run>/run.json` (`duration_seconds`, `tool_call_counts`) and cite measured calls, not the docs estimate.
- A pass on a large skill can run past 10 minutes. Run it with `--background`; a foreground terminal call killed at its timeout writes no report even though edits already landed.
- Hermes snapshots before every Curator run; `hermes curator ledger` lists the per-patch entries. Do not point anyone at snapshots or archives: an old copy found later reads as current.
- The plainest setup is config only: `hermes -p <handle> config set curator.consolidate true` and `curator.interval_hours 24` on every profile.
- Shorter skills are the goal: do not audit or restore Curator cuts unless an agent actually errs for lack of one.
- Keep trial copies outside pruned scratch dirs and outside `memories/`, and delete them when the trial ends.

## What the Curator can and cannot do to repo-resident skills

- Hermes loads symlinked skill directories, `skills.external_dirs` skills and `skills.create_dir` skills normally, and `skill_manage` writes through to the real file.
- Hermes writes a patched skill where it loaded from: a repo skill reached through `external_dirs` is edited in the shared checkout, dirtying it. Lock every role skill in every profile (`hermes -p <handle> curator lock <skill>`): it stays readable but agent writes are refused. `hermes curator adopt <skill>` hands an unmarked profile skill to the Curator.
- The Curator's scan does not descend into a symlinked directory, so a linked skill is invisible to its staleness and archive pass.
- Skills in `external_dirs` or `create_dir` are read-only to the Curator; its model pass changes nothing there.
- `curator archive <name>` on a symlinked skill moves only the link into `.archive/`; the repo file stays, so the profile and the repo disagree.
- So pruning, trimming and promoting repo-resident skills (agent lessons into role skills) is {{devops.name}}'s job, by PR. New skills land in the repo through `skills.create_dir`, with no symlinks.

## Scheduled jobs

- For local jobs use Hermes cron (`hermes cron create`), not a GitHub Action: profiles and the gateway are local, so a local file needs no commit to main, no conflicts, no Actions minutes.
- `--no-agent --script <file>` runs a script at zero tokens; empty stdout is silent, non-zero exit delivers an error. A script printing `{"wakeAgent": false}` as its last line skips an LLM job (the "only if work built up" gate).
- Cron scripts must live in the Hermes `scripts/` dir (no symlinks); keep the source in the repo and install a copy.
- OS crontab is right when the thing watched is Hermes itself (e.g. `scripts/sync_shared_checkout.sh`).
- `gh` in Actions or cron needs `GH_TOKEN` and explicit `permissions:`; without them it exits non-zero.
- A helper that catches a failure and returns `[]` turns an outage into a plausible, wrong output ("0 issues" for days). Let it raise so the job fails and alerts.

## Testing Hermes behaviour without touching real profiles

- `hermes profile create <name> --clone-from <handle> --no-alias` (`--no-skills` conflicts with clone), then
  empty its `skills/`, build the cases (links, external dir, plain skill), run `hermes -p <name> curator
  list-unmanaged | adopt | archive | run --consolidate --sync`, and `hermes profile delete <name> -y` after.
  `adopt --all-unmanaged` prompts for y; pipe `echo y`.
- Put test material in a throwaway dir and delete it, the profile and any scripts when done.
