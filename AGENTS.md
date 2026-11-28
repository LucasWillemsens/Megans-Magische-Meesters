# Repository guidance

## Commands
- Run `python3 manage.py check` before `python3 manage.py test`.
- The check currently warns `staticfiles.W004` because configured `assets/downloaded/` is absent; it is ignored by Git.
- Run one test with `python3 manage.py test MMM.tests.BattleFlowTests.test_end_turn_defers_bot_turn_to_enemy_phase_get`. Frontend contract assertions are also in `MMM/tests.py`; there is no separate app frontend test runner.

## Architecture and behavior
- `mysite/settings.py` wires the root URLs to `MMM.urls` and configures Django's Jinja2 backend with `mysite.jinja2.environment`. Templates live under `MMM/jinja2/MMM/`, use Jinja2 syntax, and the environment uses `StrictUndefined`.
- `MMM/models.py` owns game state and rules; `MMM/views.py` orchestrates requests, bot turns, and specials; `MMM/special_timeline.py` builds special-action animation timelines. Board interaction JS/CSS lives in `var/www/static/`.
- Card state uses negative lanes for deck positions (`inDeck=True`), lane `0` for hand, and lanes `1–4` for the board. Card types `0–3` map to lanes `1–4` in order.
- Turn limits are enforced by `BattleParticipant.drawCard()` / `playCard()`; `getTurnAllowances()` feeds the board's `#turnLimits` data and client-side staged-action guards. Keep these limits in sync.
- Plays/flips are staged in cookies keyed by `GameCard` ID with a JSON payload (`laneValue`, `sourceLane`, `sourceOrdinal`, `flipFaceUp`); `boardAction()` consumes them via `playcards()`. On `end_turn`, the POST does not run the bot: it marks the enemy phase, and the next `viewBoard()` GET runs `_run_bot_turn()`. Preserve this phase/animation flow when changing board actions.

## Way of working

- The way of working serves one purpose: pursuing and refining fun features in the quickest way that minimizes bugs. It never optimizes for volume — adding a large amount of mechanics and completing all goals in the roadmap, ending up with a messy game riddled with side effects, is failure, not progress. The roadmap is a menu of fun-feature opportunities, not a completionist contract.
- Adding something new stays easy and smooth: a new feature fits neatly into the project and the structure of the game adapts to it, because changes and additions are inevitable.
- At a new requested change, the whole context it touches is understood before anything changes, and the change itself is understood completely and planned roughly — enough to align with the user, never in detail that restricts future adaptation.

## User-centric requirements, plans, and tests

- Requirements and plans come from the user and speak in terms of what the user sees and can do: agent-derived scoping is never encoded as agreed specification — preserve user input and mark unresolved choices as open. Roadmap descriptions and their acceptance criteria specify user-visible, checkable behavior that survives renames; naming files and describing seams and concerns is the allowed specificity, and a one-line fix never becomes a roadmap entry.
- Testing is the art of having less: tests are not encouraged. When the work is done, check it actually solved the goal with one broad end-to-end test that only works if the goal is done; when touching tests, clean them up or merge them into more meaningful ones; unit tests are near-useless beyond the coding agent verifying itself. A test that is kept asserts what the user sees — rendered, observable behavior — never the literal text of sources or markup shells. The `coding` skill's Testing section carries the detail with good/bad exemplars.

## Generated roadmap and CI
- `README.md`'s `## Roadmap` section is generated from `roadmap/` and `done/` by `python3 scripts/update_roadmap.py`; edit those source descriptions instead. The updater also moves flat `done/` entries into the roadmap's nested structure.
- `python3 scripts/ci.py` can fetch, update `done/` and the README, stage **all** changes, commit, push, and open a PR; run it only when explicitly requested. `--dry-run` still runs tests and the README updater, which can move `done/` entries.

## Memory
- Insights bubble up between sessions through memory files co-located with the roadmap goals that produced them. Every agent reads the memory covering its scope before working and distills durable insights upward:
  - `roadmap/<goal-path>/scratchpad.md` — short-term working journal of one goal; sessions append one dated section (`## YYYY-MM-DD — what this session did`) with short bullets: state, discoveries, decisions, next. It holds live state only: when a work thread completes, the session that completed it distills durable insights into the lessons and deletes the thread's sections — the record of finished work is its materialized result, and git history preserves the rest.
  - `roadmap/<area>/lessons.md` — lesson log covering the multiple goals of a goal directory, appended when a goal completes or a PR is reviewed.
  - `roadmap/<goal-path>/candidates.md` — rule candidates observed across one or more PRs against that goal, citing PR evidence. A resolved candidate — promoted, absorbed into a covering rule, or withdrawn — is removed; the rule version log records the outcome.
  - `rules/` with the `rules.md` version log — repo-wide, release-versioned rules: the longest memory, promoted from candidates with user approval and implemented where their scopes imply.
- The consolidation, thread-cleanup, PR-recording, and candidate-resolution protocols live in the `memory` skill; the mechanics of promoting or absorbing into rules live in the `rules-management` skill. The README generator and CI matcher ignore these files — only `description.txt` counts.

## OpenCode
- Root `opencode.json` selects the `devops` agent; its roadmap workflow instructions are in `.opencode/agents/devops.md`, the CI pipeline workflow in the `ci` skill. Code standards live in the `coding` skill.
