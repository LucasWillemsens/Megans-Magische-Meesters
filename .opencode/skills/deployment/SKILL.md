---
name: Deployment
description: Operate the paintedpillars.com deployment managers for Megans Magische Meesters — authorization rules for scripts/production.py (deploy [--force] | status | stop) and scripts/pr_environments.py (sync | status | rebuild | stop), --force semantics, and the post-run smoke-test checklist, pointing to scripts/production.md and scripts/pr_environments.md as the source of truth. Use when the user asks to deploy production, check or stop the live site, or sync, rebuild, or stop the per-PR test environments.
---

# Deployment

`scripts/production.py` serves production at https://www.paintedpillars.com/
from the `main` branch of the selected source repository — `megans`
(Megans-Magische-Meesters) or `magical-masters`; `scripts/pr_environments.py` builds and
serves one environment per eligible PR — megans PRs at
`https://pr-<number>.paintedpillars.com/`, magical-masters PRs at
`https://mm-pr-<number>.paintedpillars.com/`. Both work inside gitignored
`var/deployments/` runtime state, which must never be committed.

Everything runs on the paintedpillars.com VPS, over the SSH alias
`mmm-vps` (user `lucas`); `mmm-vps-root` is only for systemd units. The
local machine serves nothing: run a manager locally only for the docs'
local-mirror smoke test. Their docs
are the source of truth — usage, gates, environment, runtime layout,
security boundary, routing, and full smoke-test procedures live there,
never restated here and never written into the scripts as docstrings or
comments:

- `scripts/production.md` — read before running `scripts/production.py`
- `scripts/pr_environments.md` — read before running `scripts/pr_environments.py`

## Authorization

These managers touch the live production server and its SQLite database, and
`sync` publishes PR comments. Every invocation requires an explicit user
request: `deploy`, `stop`, `sync`, and `rebuild` run only when the user asks
for that outcome; `status` runs when the user asks for the current deployment
state or while handling their deployment request. Never run a manager on your
own initiative. The one standing exception is the fixed finishing step of
implementation work: after implementing and verifying a change, the coder and
build agents push its branch and, when it already has an open PR, run
the PR-environment `sync` on the VPS for that PR's repository (Commands
below) so the PR test environment serves the new head; for a new branch, the devops orchestrator delegates that sync to the
deployment agent right after `gh pr create`. Production
(`scripts/production.py`) is never part of that step.

`deploy` skips the rebuild when `main`'s head is already deployed and
serving; `--force` re-runs the gates and swaps the server anyway. Pass
`--force` only when the user explicitly asks for a forced redeploy.

`--source megans|magical-masters` switches which repository production
serves; pass it only when the user explicitly asks to switch. The selection
persists in production state — `status` shows it and a bare `deploy` keeps
it. Before a switch, back up `production/db.sqlite3` as the Source selection
section of `scripts/production.md` describes. Rollback, on the user's
request: `stop`, restore that database backup (only when the user wants the
state written meanwhile discarded), then
`ssh mmm-vps '~/MMM/bin/production deploy --source megans --force'`. `deploy`
refuses when the working repository is not on `main` — report it; never
switch that checkout's branch yourself.

## Commands

Production always goes through the VPS wrapper. It loads
`~/MMM/production.env` and runs the magical-masters checkout's manager
against the production slot; a bare `python3 scripts/production.py`
targets the wrong state:

```
ssh mmm-vps '~/MMM/bin/production deploy [--force]'   # fetch the selected source's main, run gates, swap the server
ssh mmm-vps '~/MMM/bin/production deploy --source <megans|magical-masters> [--force]'   # switch the served source
ssh mmm-vps '~/MMM/bin/production status'            # source, head commit, deploy time, pid/port, failures
ssh mmm-vps '~/MMM/bin/production stop'              # stop the gunicorn process
```

PR environments: each repository has its own manager on the VPS. Run the
one for the PR's repository, with `sync`, `status`, `rebuild <pr>`, or
`stop <pr>`:

```
ssh mmm-vps 'cd ~/MMM/repo && python3 scripts/pr_environments.py <command>'   # megans-magische-meesters PRs (pr-<n>)
ssh mmm-vps '~/MMM/bin/pr-environments-mm <command>'                         # magical-masters PRs (mm-pr-<n>)
```

`sync` discovers PRs, rebuilds changed ones, publishes, and rewrites
routes. `status` lists the recorded environments. `rebuild <pr>` forces one
PR's environment back up, evicting another if needed. `stop <pr>` stops
one environment and keeps it for a later rebuild. Systemd timers already
run both syncs every 5 minutes, so a manual `sync` only makes a new head
serve sooner.

## Smoke-test checklist

Verify before reporting success — a command's clean exit is not proof:

- **After `deploy`:** `status` shows `ready` with the expected source and
  head sha and a running pid; the title page returns 200 (curl the production port with the
  `Host: www.paintedpillars.com` header, or the public URL). Static checks
  through Cloudflare need a cache-busting query string and a read of
  `cf-cache-status` — cached 200s and 404s can mask the real origin state
  for hours. A failed gate leaves the old server serving: report the
  recorded failure from `status`; do not fix or retry without the user.
- **After `sync` or `rebuild <pr>`:** `status` lists the PR `ready` on its
  port and its title page returns 200. A failed build records `failed` and
  publishes no URL — report the failure message. A fork PR must come back
  `rejected` with no checkout and no PR comment; anything else breaks the
  security boundary — stop and report.

The exact commands and full end-to-end procedures — the local-mirror
production smoke test and the VPS proxy-and-tunnel test — are in the
Smoke test sections of the two docs above. Host details — services,
tunnel, DNS, and rollback to megans or to WSL — are in the Host sections
of the two docs.
