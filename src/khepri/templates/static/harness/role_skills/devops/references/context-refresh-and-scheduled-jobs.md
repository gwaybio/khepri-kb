# Context refresh, agent memory and scheduled jobs

Goal ({{pi_name}}): each night every agent's starting context is fresh, current, and tells it where to look things up, so no agent burns context catching up.

## What the mechanisms really do

Whatever your agent runtime offers (a skill curator, a nightly summary script, session search), check what each one actually works on before relying on it: which skills it can edit (repo skills reached read-only are not), whether it uses a model, and whether anything loads what it writes. A script that writes files nobody loads refreshes nothing.

None of these corrects notes against ground truth, shrinks a running session, or tells agents where to look. Do not call any of them "dreaming": in the literature, dreaming is a model reviewing transcripts and memory notes offline, correcting wrong notes against the transcript, keeping the always-loaded layer small, and building an index. It is not built here; do not describe it as running or build any of it without {{pi_name}}'s go. Cite sources when asked; do not assert it from memory.

## Agent memory

- Runtime memory files are usually copied into the prompt once at session start; mid-session writes show only in the next session. The model decides what to save, so the file drifts: it accumulates defaults, stale issue numbers and false claims about the runtime.
- Memory is per agent, never shared. Anything already in `SOUL.md` or `AGENTS.md` should not be in memory (one home per fact).
- Small models sometimes say "saved" without calling the memory tool; check the file.
- Know which files load: the soul always, memory snapshots, `AGENTS.md` from the working directory, skills only when loaded. An agent whose working directory is not the repo loads no `AGENTS.md`.

## Automated skill trimming

- A model pass that trims a skill drops mostly lookups (standard gh/git syntax, CI recipes). Shorter is the goal: do not audit or restore the cuts unless an agent actually errs for lack of one.
- Cite measured cost (calls, seconds from the run's own log), not a documentation estimate. Run long passes in the background; a foreground call that times out may write no report even though edits already landed.
- Do not point anyone at snapshots or archives of old skill text: an old copy found later reads as current.
- Keep trial copies outside short-lived scratch dirs and outside memory folders, and delete them when the trial ends.

## Skills and where edits land

- Skills shared by all agents (role skills) are edited through a worktree PR, never by an automatic pass; they are read-only by convention (soul rule), not by lock.
- A runtime writes a patched skill where it loaded it from: a repo skill loaded from the shared checkout is edited in the shared checkout, which strands the edit. Agents write new skills into their own `agent_skills/<handle>/` folder in the agent-skills worktree (`references/skill-layout-and-splitting.md`).
- Each agent keeps a personal skill for what it learned beyond its role skill; a periodic {{devops.name}} pass proposes promoting reusable personal lessons into role skills (by PR).

## Harness for a nightly job

- A job that only reads local state (profiles, local files) belongs in a local scheduler, not a GitHub Action: no commit to main, no conflicts, no Actions minutes. A job that changes the repo for everyone belongs in a workflow.
- A zero-token script can gate a model job: run the model only when enough work built up. Empty output stays silent; a non-zero exit reports an error.
- Keep the script's source in the repo and install a copy where the scheduler runs it.

## Testing runtime behaviour without touching real agents

Clone a throwaway agent profile, build the cases there (linked skill, external dir, plain skill), run the behaviour, and delete the profile, test material and scripts when done.

## Scheduled-job failure rules

- `gh` in Actions or cron needs `GH_TOKEN` and explicit `permissions:`; without them it exits non-zero.
- A helper that catches the failure and returns `[]` turns an outage into a plausible, wrong output (a briefing that says "0 issues" for days). Let it raise so the job fails and alerts.
