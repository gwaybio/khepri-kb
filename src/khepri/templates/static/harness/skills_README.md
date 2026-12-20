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
- **If you run on Hermes:**
  - Every profile lists the whole `role_skills/` folder of the shared checkout in `skills.external_dirs`.
  - Each profile sets `skills.create_dir` to its own `agent_skills/<handle>/` folder in a long-lived agent-skills worktree, so a skill the agent creates or patches lands in the repo.
  - Lock role skills in every profile (`hermes -p <handle> curator lock <skill>`): Hermes then refuses an agent's write to them, so an agent cannot dirty the shared checkout. The lock lives in the profile's `skills/.usage.json`, outside git.
  - The Hermes Curator does not edit skills in `external_dirs` or `create_dir`: pruning, trimming and promoting agent skills into role skills is done by PR.
