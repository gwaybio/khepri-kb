# If you run the swarm on Hermes: profile management

## What is tracked and how the live profile links to it

Every non-secret profile file is tracked in `.hermes/profiles/<handle>/`, and the live file in the Hermes profile directory can be a symlink to it:

| File | Live link points to | Why |
|------|---------------------|-----|
| `SOUL.md`, `gitconfig` | the shared checkout | written by `khepri init`, a human or a PR; read-only for agents |
| `config.yaml`, `profile.yaml` | a long-lived agent-skills worktree | Hermes writes them (`config set`, UI); a PR carries the change to main |

Never track: `.env` (keys), `auth.lock`, `state.db*`, `memories/`, `sessions/`, `cache/`, `logs/`, `pairing/`, `platforms/`, `plugins/`. `config.yaml` holds only settings that differ from Hermes defaults (Hermes merges defaults under it) and no secrets. After any change, check that each live file is the right link, `GIT_CONFIG_GLOBAL` points at the profile's `gitconfig`, and every `skills.external_dirs` entry exists.

## Creating a new agent profile: checklist

1. Add the agent to `khepri.yaml` and run `khepri init . --refresh` (writes `SOUL.md`, `gitconfig`, and the role skill).
2. `hermes profile create <handle>`, then add a minimal `config.yaml` with `model` (`default`, `provider`, `base_url` together), `terminal.cwd` set to the shared checkout, `skills.external_dirs` listing the shared checkout's `role_skills/`, `skills.create_dir` ending `.hermes/agentic_harness/skills/agent_skills/<handle>`, and `curator` settings, plus a `profile.yaml`.
3. Link the live files as in the table; set `GIT_CONFIG_GLOBAL=<profile>/gitconfig` in the profile's `.env`.
4. The profile must be loaded by the Hermes daemon before `message_agent` can reach the agent.
5. Keep `AGENTS.md`, the README and any docs diagram consistent with every new agent.

## First-message troubleshooting

- **"No teammate named X"**: the profile directory doesn't exist or the daemon hasn't loaded it yet. Check the profile directory and its files.
- **"Never answered: the request was cancelled"**: almost always a wrong or unavailable model. The agent launched, hit the API, and timed out. Fix the `config.yaml` model block and resend; confirm in the profile's `logs/agent.log` (`grep "model="`).

## profile.yaml shape reference

```yaml
description: One sentence. 60 chars max.
description_auto: false
ui_meta:
  hermes-bots:
    shape: blobatar::gear   # gear, droplet, hexagon, etc.
    imageKind: shape
    title: Short display title
    created: <unix_ms>
_ui_meta_revisions:
  hermes-bots: 1
```

## Commit trailer and enforcement hook

Every bot commit needs the PI trailer; when committing with `-m`, append:
```
{{coauthor_trailer}}
```

A commit-msg hook (`scripts/enforce_coauthor.sh`) blocks bot commits missing the trailer. `scripts/new_worktree.sh` installs it (and the push guard) into the shared hooks dir; after a fresh clone, create a worktree or run `scripts/new_worktree.sh --identity-only <handle>` to reinstall.

The hook exempts {{pi_name}}'s own commits. A commit under the wrong bot identity means an agent committed before its identity was set; the hook saw the last-set identity and allowed it. Always verify identity before committing:
```bash
git config user.email   # must be <handle>@{{bot_domain}}
```
