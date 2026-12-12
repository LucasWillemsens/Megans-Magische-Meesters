# Scratchpad — refactor-parallel-project

## 2026-12-12 — live state

- State: planning done for the two repositories (`magical masters`, `authentic software engineering platform`) and the `hosted-production-environment` subgoal; all decisions live in the description files. The scaffolding-location seam (`MMM_SCAFFOLDING_REPO`) is built, and the game-location seam (`MMM_GAME_REPO`) is built on a branch. Both GitHub remotes still need creating by the user — local `gh` is authenticated as AuthenticXP, not LucasWillemsens.
- Built on branch `ci-game-repo-seam` (pushed, no PR yet): `MMM_GAME_REPO` in `scripts/ci.py` and `scripts/update_roadmap.py`, the mirror of `MMM_SCAFFOLDING_REPO`. cwd, pull, tests, the diff matcher, and `README.md` follow it. When the two settings resolve to different directories, `commit_and_push` first commits `roadmap/ done/ ci_fixes/` straight to main in the scaffolding checkout (it warns and skips when that checkout is not on main). Game paths then keep the existing PR flow. When both settings resolve to the same directory, behavior is unchanged. Verified with dry-runs on both configurations.
- Open: `scripts/production.py` and `scripts/pr_environments.py` are MMM-specific (their gates run the game repo's `manage.py`), so deployment ownership between the two repositories is still undecided.
- Next: scaffolding-repository and fresh-game-repository wait on the user creating the remotes; hosted-production-environment can start at its step 1 independently.
