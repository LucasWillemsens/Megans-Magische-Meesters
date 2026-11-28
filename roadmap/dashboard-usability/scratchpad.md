## 2026-11-28 — planning

- Existing dashboard at `MMM/dashboard_views.py`, `MMM/dashboard_data.py`, `MMM/jinja2/MMM/dashboard.jinja2`, and `var/www/static/dashboard.{css,js}` is gated by feature flag and designated admin account. It shows roadmap and done descriptions separately, rules, contexts, agent definitions, local OpenCode session metadata/first prompt, and supports editing root `STEERING.md`.
- Dashboard local DB path is `~/.local/share/opencode/opencode.db`; database currently contains `session_v2` and `session_message` data queried read-only. Session message content is not yet exposed as history. Locally observed session store also has WAL/SHM files.
- Admin page is `MMM/jinja2/MMM/index.jinja2` at `MMM: index`; it does not currently link the dashboard.
- Existing repository has only one `scratchpad.md` and no `lessons.md` or `candidates.md` in roadmap/done/rules. Rule definitions live in `rules/*.md` with a root `rules.md` version log.
- Existing `roadmap/agent-loops/dashboard` covers a different agent-loop dashboard scope. This new area follows the requested dashboard-usability grouping and its five user-provided items.
- Open decisions intentionally left unspecified: where/how candidate ordering is persisted and its scope; what file types/paths count as all files shown and whether edits may create/delete files; which OpenCode message kinds/parts and how much history to show; exact visual tree controls. Keep requirements user-visible and ask if implementation requires a product choice.

## 2026-11-28 — scaffolding migration decision

- The migration belongs under `refactor-parallel-project`, not `dashboard-usability`: the user chose two new repositories, and dashboard continuity is an acceptance criterion within the scaffolding-repository goal.
- Current dashboard data resolves through `settings.WORKING_REPO`; production injects `MMM_WORKING_REPO`. Update the deployment configuration to point at the canonical scaffolding checkout while retaining working-project session association.
- User confirmed `scripts/ci.py`, `scripts/update_roadmap.py`, CI tooling, `ci_fixes/`, root `opencode.json`, and `.opencode/` package metadata/dependencies are scaffolding. The generated README stays with the game repo.
- The user said `scripts/` is scaffolding except production necessity. `production.py` and `pr_environments.py` are Painted Pillars/MMM-specific deployment managers, and their gates need the game repository's `manage.py`, tests, static assets, and Django project. They cannot simply move into a reusable scaffolding repository without preserving a game-specific deployment integration; the new plan leaves ownership open pending the new repo/deployment decision.
- OpenCode's `~/.local/share/opencode/opencode.db` contains local session data and WAL/SHM files; link/query it through scaffolding tooling rather than versioning private database contents.
- User explicitly replaced the old in-repo parallel Django app with a fresh game repository. Refactor views, templates, and parity goals now apply to the fresh repo; feature parity remains separate from the dynamic-rules gameplay change.
- Remaining choices: repository names/remotes/locations; Git-history split/preservation; whether the game repo replaces the current paintedpillars.com deployment and where deployment managers live.
