# Skills

Every skill an agent loads lives here, in git, as one live copy.
One folder per skill with a `SKILL.md` (and optional `references/`).

```
.hermes/agentic_harness/skills/
  role_skills/<handle>/<skill>/    what the role requires; read-only for the agent; changed by PR (or khepri.yaml + `khepri init . --refresh`)
  agent_skills/<handle>/<skill>/   what that agent learned beyond its role skill; the agent writes here
```

- **Role skills.**
  Every agent has one, named in its `SOUL.md` ("Your role skill is ..."): {{orchestrator.name}} `{{skill.orchestrator}}`, {{extractor.name}} `{{skill.extractor}}`, {{grounder.name}} `{{skill.grounder}}`, {{verifier.name}} `{{skill.verifier}}`, {{curator.name}} `{{skill.curator}}`, {{statistician.name}} `{{skill.statistician}}`, {{graph_builder.name}} `{{skill.graph_builder}}`, {{infra_engineer.name}} `{{skill.infra_engineer}}`, {{devops.name}} `{{skill.devops}}`.
  Any agent can read any role skill; its own is the one it loads first.
  Each skill holds what only that role needs; the shared rules stay in `AGENTS.md`.
  `khepri init . --refresh` regenerates `role_skills/`: change role skills through khepri's templates or `khepri.yaml`, not by hand.
- **Agent skills** are written by the agent and reach main through a PR. The folders start empty.
- **Wiring a runtime:** point every agent at the whole `role_skills/` folder of the shared checkout (read-only) and at its own `agent_skills/<handle>/` folder in a long-lived agent-skills worktree (writable), so a skill an agent creates or patches lands in the repo and reaches main by PR. If your runtime can make skills read-only per agent, do so for role skills: an agent edit there would dirty the shared checkout.
- Automated skill curation (pruning, trimming, promoting agent skills into role skills) is done by PR, never in place.
