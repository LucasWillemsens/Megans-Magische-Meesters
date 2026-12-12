# Lessons — decisions-and-critic

## 2026-12-12 — Failure signals belong in the script, not in the agent's judgment

- A judging agent told to "check the objective signals yourself" gathers nothing reproducible: give it a printed section instead. `failure_signals()` in `scripts/session_report.py` gathers PRs closed unmerged, failing checks, changes requested, reverts, and commits authored outside the agent identity; the retrospective reads the section and lost its five `gh` grants, and the dashboard's Problems panel calls the same function through `gh_executable()` — one implementation, three consumers.
- A signal group that cannot be read prints `unavailable: <reason>` and counts as unknown, never as clean; the report never fails because `gh` is missing or the network is down. Only the git-derived lines repeat byte-identically over a closed window — live PR state cannot.
- The git signals use `git log --no-merges` (critic-approved, co-owned): GitHub merge commits are authored both as `bot` and as the user's own name, so counting them would fake "user direction arrived directly" on every routine PR merge. `--no-merges` still walks merged parents, so the user's real commits and reverts stay in the window.
- The dashboard can reuse a standalone script directly: `MMM/dashboard_data.py` loads it by path with `importlib.util` (the `_script_module` helper, already used for `rules_format.py`), so script and web app share one function without a package.

## 2026-12-12 — Day report and the daily retrospective trigger

- `scripts/session_report.py` reads the local OpenCode storage read-only: per-session token counts come from the running server (`service.json`) and fall back to `session_v2`'s token columns, which agree exactly for idle sessions; failed tool calls are `session_part` rows with `state.status` `error`, split by `state.error.type` into `permission.rejected` and `tool.execution`. Two runs over a closed day are byte-identical.
- An automation whose prompt targets a subagent cannot be created from a subagent session (`Subagent depth limit reached (1)`; both `to.subagent` and `to.session` are rejected) — automations must be created from a depth-0 session. The daily retrospective cron ("0 19 * * *", Europe/Amsterdam) now exists and has fired.
- The retrospective runs `mode: all`, so the depth-0 automation can prompt it as a subagent while a user or dashboard prompt can still start it directly; the day report is its input either way.

## 2026-12-01 — Remote agent decisions and independent review

- Independence in a critic review can come from process boundaries rather than a different model family: use a fresh, read-only subagent with no subagent grant or shared session context, and constrain each invocation to one proposal and a single disposition.
- A dashboard prompt that names a goal's delivery can authorize the work through opening a PR while leaving merge as the user's gate; carry the decision, rejected alternatives, and critic disposition into the PR description.
- When a prompt is too vague to execute without inventing product direction, preserve the unresolved question as an explicit `Parked question:` line in the goal scratchpad or `roadmap/ideas.md`; resolving it rewrites that same line as `Resolved question: <decision>`.
- → The `independent-critic-review-by-structural-separation` candidate was withdrawn (2026-12-12, user decision): the independence contract is already carried by `.opencode/agents/critic.md` (read-only subagent, no subagent grant, one proposal per invocation) and the first lesson above. No versioned rule was added.

