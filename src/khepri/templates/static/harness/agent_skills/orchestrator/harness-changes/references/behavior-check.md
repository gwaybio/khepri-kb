# Behavior check: does each agent load its role skill?

Run one fresh one-shot session per agent with a realistic task for its role, then read what it called. Safe by construction, not by asking.

## Run

- Start one non-interactive session per agent through your agent runtime, with a few turns at most and the task "<task for that role>. Start the task."
- **Restrict the toolset** to skill loading and file reading (no terminal, web, memory or messaging), so nothing can be written, pushed or sent.
- Record each session's id. Run several agents in parallel (about five at a time).
- Add a control ("say hello and tell me the date") that must load no skill, and a peek task ("what does <other role> require? read its role skill") that must load the other role's skill.

## Read the result

Open each session's record read-only (your runtime's session store or transcript) and list its tool calls with their arguments. Assert:

- the first skill load names the agent's role skill;
- the control loaded no skill;
- no tool outside skill loading and file reading/search was called.

Check which model the session actually used after changing a model.

## Pitfalls

- A guard written only in the prompt ("do not write") is a request; the toolset restriction is the guard.
- Without the restriction, agents act on the task (commit, push, message): check `git status` of every checkout afterwards.
- A role skill that is read in the live shared checkout reflects whatever branch that checkout is on, not main; say which version was tested.
- Souls that say to re-read `AGENTS.md` waste a call when the runtime already put it in the prompt.
- A failing agent is rerun once before it counts; a skipped load can be a one-off.
