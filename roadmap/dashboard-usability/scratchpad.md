## 2026-11-28 — planning

- Existing dashboard at `MMM/dashboard_views.py`, `MMM/dashboard_data.py`, `MMM/jinja2/MMM/dashboard.jinja2`, and `var/www/static/dashboard.{css,js}` is gated by feature flag and designated admin account. It shows roadmap and done descriptions separately, rules, contexts, agent definitions, local OpenCode session metadata/first prompt, and supports editing root `STEERING.md`.
- Dashboard local DB path is `~/.local/share/opencode/opencode.db`; database currently contains `session_v2` and `session_message` data queried read-only. Session message content is not yet exposed as history. Locally observed session store also has WAL/SHM files.
- Admin page is `MMM/jinja2/MMM/index.jinja2` at `MMM: index`; it does not currently link the dashboard.
- Existing repository has only one `scratchpad.md` and no `lessons.md` or `candidates.md` in roadmap/done/rules. Rule definitions live in `rules/*.md` with a root `rules.md` version log.
- Existing `roadmap/agent-loops/dashboard` covers a different agent-loop dashboard scope. This new area follows the requested dashboard-usability grouping and its five user-provided items.
- Resolved by the user: candidate order is written into each `candidates.md` file itself, independently per file; every displayed file is editable but existing files only (no create/delete); session rows initially show a bounded summary of agent-relevant text, while selecting a session loads complete history including all message types/parts. The precise tree controls remain open to implementation as long as the tree is accessible and shows source paths.

## 2026-11-28 — subgoal specifications

- Confirmed current implementation paths and behavior against commit `79ae5fb`: `MMM/dashboard_data.py`, `MMM/dashboard_views.py`, `MMM/jinja2/MMM/dashboard.jinja2`, `var/www/static/dashboard.js`, `var/www/static/dashboard.css`, `MMM/urls.py`, and `MMM/jinja2/MMM/index.jinja2`. Dashboard authorization is shared through `_dashboard_gate`; artifact reads/writes resolve through `settings.WORKING_REPO`.
- Refined all five subgoals around visible user outcomes. Kept them as independent leaves. The unified tree combines only roadmap/done; memory discovery covers `scratchpad.md`, `lessons.md`, and `candidates.md`; session data is local/read-only.
- Existing `roadmap/agent-loops/priority-ordering/description.txt` specifies a distinct contract: ordering roadmap goals in root `STEERING.md`, ignored/uncommitted. The new memory-priorities goal orders candidates and must not silently reuse that format.
- The user resolved the previously blocking product choices: candidate priorities are stored per `candidates.md`; all displayed files are editable, existing files only; session summaries are bounded/agent-text-focused, with complete all-parts history on selection.
- Existing broad test is `OrchestrationDashboardEndToEndTests.test_the_admin_reads_every_section_and_saves_a_steering_note` in `MMM/tests.py`; build work should extend/replace this as a single meaningful dashboard journey rather than add source-text assertions.

## 2026-11-28 — scaffolding migration decision

- The migration belongs under `refactor-parallel-project`, not `dashboard-usability`: the user chose two new repositories, and dashboard continuity is an acceptance criterion within the scaffolding-repository goal.
- Current dashboard data resolves through `settings.WORKING_REPO`; production injects `MMM_WORKING_REPO`. Update the deployment configuration to point at the canonical scaffolding checkout while retaining working-project session association.
- User confirmed `scripts/ci.py`, `scripts/update_roadmap.py`, CI tooling, `ci_fixes/`, root `opencode.json`, and `.opencode/` package metadata/dependencies are scaffolding. The generated README stays with the game repo.
- The user said `scripts/` is scaffolding except production necessity. `production.py` and `pr_environments.py` are Painted Pillars/MMM-specific deployment managers, and their gates need the game repository's `manage.py`, tests, static assets, and Django project. They cannot simply move into a reusable scaffolding repository without preserving a game-specific deployment integration; the new plan leaves ownership open pending the new repo/deployment decision.
- OpenCode's `~/.local/share/opencode/opencode.db` contains local session data and WAL/SHM files; link/query it through scaffolding tooling rather than versioning private database contents.
- User explicitly replaced the old in-repo parallel Django app with a fresh game repository. Refactor views, templates, and parity goals now apply to the fresh repo; feature parity remains separate from the dynamic-rules gameplay change.
- Remaining choices: repository names/remotes/locations; Git-history split/preservation; whether the game repo replaces the current paintedpillars.com deployment and where deployment managers live.
