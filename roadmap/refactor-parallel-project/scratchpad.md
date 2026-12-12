## 2026-12-12 — hosted-production-environment subgoal added (orchestrator)

- User asked to extend the refactor goal with setting up a new hosted production environment for the refactored `magical masters` code to run in, distinct from the paintedpillars.com deployment of the current repo.
- Added subgoal `hosted-production-environment` with acceptance criteria scoped to "an environment exists and is reachable/deployable independently" — left hosting location, deployment-manager reuse, and server checkout layout as open questions for the planner, since those are infra decisions not yet stated by the user.
- Not merged into fresh-game-repository: that goal's deployment-source selector only lets production *choose* which repo to serve from; it does not stand up a place for `magical masters` to run. Kept as a separate subgoal so the selector and the hosting target can be planned/built independently.

Parked question: none — the planner should ask the user directly for the hosting-location/deployment-manager choices listed in hosted-production-environment/description.txt when it plans this subgoal.

## 2026-11-28 — two-repository migration planning

- Replaced the proposed second Django app inside this repository with two independent repository goals: shared scaffolding and a fresh game codebase. The view/template/parity goals now target the fresh game repository.
- Scaffolding ownership reflects user decisions: roadmap, done, rules, workflow/CI tooling, OpenCode configuration/package metadata, and session-db integration belong to scaffolding. Generated README remains in the game repository.
- `scripts/production.py` and `scripts/pr_environments.py` are Painted Pillars/MMM-specific; their gates execute the game repo's `manage.py` and static collection. The request says all scripts move unless production needs them; these do. Keep outside shared reusable scaffolding pending an explicit deployment ownership choice, rather than claiming they can move unchanged.
- Dashboard uses `WORKING_REPO` and deployed `MMM_WORKING_REPO`; its canonical path must target the scaffolding checkout. Dashboard continuity is subsumed into the scaffolding repository end-to-end check, so removed the duplicate dashboard-usability leaf.
- User resolved repository planning decisions: names are `magical masters` and `authentic software engineering platform`; both begin with fresh Git histories, and the game README starts fresh rather than deriving from the current roadmap.
- User will create both GitHub remotes under the intended account because local `gh` authentication is AuthenticXP, not LucasWillemsens. Assume sibling checkouts under `/home/lucas/MMM/` locally and parallel repository folders in actual/server usage.
- The game must not replace paintedpillars.com yet. Add a selectable deployment source so production may be served from either the existing megans-magische-meesters repo or `magical masters`. This touches `.opencode/agents/deployment.md`, the deployment skill, and potentially `scripts/production.py` repo-root resolution; this selector is part of the fresh-game repository outcome, not a production cutover.
- No remaining product decisions surfaced; exact remote URLs remain a user action.

## 2026-11-28 — scaffolding-location seam landed in the CI scripts

- `scripts/ci.py` and `scripts/update_roadmap.py` now take all scaffolding data locations (roadmap/, done/, ci_fixes/) from one setting: env var `MMM_SCAFFOLDING_REPO`, default the script's own repo root, mirroring the `MMM_WORKING_REPO` pattern. Verified unset behavior byte-identical (README regenerates with no diff); with the var pointing at a relocated copy, the same README regenerates while the game repo's inputs stay untouched.
- The README stays a game-repo artefact: `update_roadmap.py` keeps writing its own repo's `README.md`; only roadmap/done inputs follow the setting. ci.py's dead constants (README_PATH, DJANGO_DIRS, STATIC_DIR) were deleted.
- Two-repo spots flagged for the move, not changed: ci.py's git/test operations still target its own repo (`run()` cwd, `os.chdir`, `pull_latest`, `manage.py test`, `django_file_prefixes`); `commit_and_push` stages `git add -A` in one repo only while done/ci_fixes writes will land in the scaffolding checkout; `run_update_readme()` spawns `scripts/update_roadmap.py` at a script-relative path, so once the scripts move, the README location needs its own resolution instead of the script's repo root.
- `ci.py --dry-run` runs the test suite and the README refresh ungated (only git ops and done/ writes are gated) — keep that in mind when previewing on a dirty tree.

## 2026-11-28 — Easiest fix for ci.py's single-repo assumptions (orchestrator)

The flagged ci.py spots (git/test/README targeting its own repo, `git add -A` + PR in one repo) are all solved by one mechanism, not four:

**Easiest fix: make ci.py take the game repo root from its own env setting (`MMM_GAME_REPO`, default = script's repo root today), the mirror image of `MMM_SCAFFOLDING_REPO`.**
- `os.chdir`/`run()` cwd, `pull_latest`, `manage.py test`, and the diff-matcher prefixes follow `GAME_REPO` (they are all game-code concerns).
- README resolution: `GAME_REPO/README.md` — update_roadmap.py gets the same setting passed through the inherited env, replacing its implicit "script's repo" assumption. One naming pair, one mental model: SCAFFOLDING_REPO for data, GAME_REPO for code + README.
- `commit_and_push` splits by file location: changed paths under the scaffolding root are staged/committed/pushed in the scaffolding checkout (direct to main — the scaffolding repo has no PR flow and starts fresh history); game-repo paths keep the existing stage/commit/push/PR flow. Two `git` invocations, no staging gymnastics needed since the checkouts are separate directories.
