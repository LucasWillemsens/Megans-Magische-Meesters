# Dashboard usability lessons

## 2026-11-28 — Dashboard usability implementation

- Under Jinja2 `StrictUndefined`, macros do not inherit request context; pass required values such as CSRF tokens explicitly as macro arguments.
- Django's messages context processor overwrites a template context key named `messages`; use a distinct key such as `sessionMessages` for application data.
- Run live checks that query the application's local database through Django's test runner and an isolated test database, never against the development `db.sqlite3`.
- Dashboard artifact reads and writes resolve against `settings.WORKING_REPO`; validate paths against that configured repository and restrict writes to displayed existing files.
- The OpenCode session summary query uses SQLite JSON1 functions and window functions; it requires SQLite 3.25 or newer.
- Keep candidate reordering local to each `candidates.md`; it is distinct from roadmap ordering in `STEERING.md`.
- For session history, constrain lookup by both session ID and working-repository directory, and keep session data read-only.

## 2026-11-29 — Dashboard redesign

- Build roadmap hierarchies by path rather than goal name: same-named goals can exist under different `done/` areas, so name-keyed child resolution can silently attach or omit the wrong node.
- A description-less container directory is not a mindmap goal; splice its listed children beneath the nearest goal ancestor to preserve the visible hierarchy.
- Reordering subgoal entries permutes the existing `- [ ]`, `- [x]`, or `- [~]` lines in place, preserving every other byte of the description file.
- Accept a `size: N` annotation only when N is an integer of at least 1; strip a valid annotation from displayed prose while retaining it in the editable raw description.
- A DOM-stub run can exercise dashboard JavaScript collection, layout, and drag-order logic without a browser, supplementing rendered end-to-end coverage.
- Keep the dashboard overview information-light and link only to sections that exist; add a card as a sibling section lands, and use that section's empty-state copy when its data source is empty.
- Put candidate priority reordering in its own top-level section while keeping candidate files editable in Memory; reuse the existing drag form and redirect the save back to the section where the interaction lives.

## 2026-11-29 — mindmap browser-DOM fix

- Close every attribute a Jinja conditional opens: a `{% if %}` that renders the opening quote of an attribute value must render the closing quote inside the same conditional — an unclosed quote makes a browser tokenizer swallow following markup into the value, while Python's lenient html.parser silently tolerates it, so rendered-markup walker tests alone cannot catch it.
- Assert browser-facing markup with a quote-faithful tokenizer (`_BrowserDom` in `MMM/tests.py`): it follows the browser rule that an attribute value runs to its closing quote, so swallowed labels and mis-nested subtrees show up as the broken tree the browser builds; a DOM-stub harness fed from that parse then exercises the real JavaScript on the browser-visible structure.
- Dashboard tab navigation runs before the mindmap block assigns its lazy layout hook, so an initial load on `#mindmap` — the redirect target of every drag save — skips the layout; a section that defers work to first show must re-check at initialization whether it is already the visible one.
- Derive drag order from one source of truth: a dragover handler that moves nodes in the DOM must also rebuild the layout's sibling order from DOM order, or the map keeps rendering the stale order and the drag looks dead until reload.
- The mindmap's drag posts goal names (last path segments) validated against one area's own children, so same-named goals under different areas stay safe: the parent path gates which siblings can be reordered together.

## 2026-11-29 — dashboard mindmap and workflows

- Resolve roadmap/done identity by relative path, not goal name: duplicate names in separate areas can otherwise attach the wrong children or disappear; description-less container directories should splice their listed children under the nearest goal ancestor.
- Keep roadmap and delivered history semantics distinct in the mindmap: selectable/deletable plan nodes are roadmap-backed, while completed records remain visible; removing a roadmap copy can therefore surface its done counterpart as history.
- Keep deletion effects explicit and bounded: strip deleted-goal entries from the nearest ancestor description, preserve the delivered record, list the exact selected paths in an inline confirmation, and only submit after confirmation.
- For per-file candidate priorities, store the marker in the candidate's own file and return edits to the section that displays the file; do not conflate candidate ordering, mindmap ordering, or shared `STEERING.md` guidance.
- Session attribution and history remain read-only and repository-scoped: constrain lookups by session ID plus working-repository directory, and treat unresolved attribution as absent rather than exposing another repository's session.
- Make overview summaries intentionally bounded and momentum-oriented; test the real repository's rendered shape before trusting a small fixture to reveal overlong output or navigation conflicts.
- When consolidating dashboard sections, preserve data seams and change only their presentation mapping; edit forms should redirect to the section where the files are now shown.

## 2026-11-29 — agent-session-history

- Enforce the session listing's age window in the SQL (`time_updated >= cutoff`) and thread the same cutoff into the summary-excerpts query, so sessions older than the window are never read at all rather than read and hidden.
- Give session fixtures ages relative to the test run's moment — fixed epoch timestamps silently age out of a 24-hour listing window as real time passes.
- A goal links a session when the goal's directory name (its slug) appears in the session's title, case-insensitively, within roughly the last week; ship the matches inside the mindmap's per-goal JSON payload with the history URL built in the view, where URL routing lives.
- One read-only connection helper (`_session_db` in `MMM/dashboard_data.py`) owns every session read; each caller answers the no-database case with its own empty state, and the older-sessions control renders only when a cheap existence query says older sessions exist.

## 2026-11-29 — memory-and-candidate-priorities

- A done root's 'Sessions:' attribution follows the `size: N` annotation convention: exactly one standalone line is honored and stripped from shown prose while the edit form's textarea keeps the raw text; a duplicate or empty line is invalid and stays visible as prose the description must fix.
- Resolve attributed session ids against the working repository's recorded sessions (directory-constrained, like every other session read) and let unresolvable ids silently drop — then the item simply orders by its files' newest modification time, the same fallback a description without any line uses.
- A done item's session stamp carries month, day, and clock (`%b %d %H:%M`): delivered work reaches back beyond the day-fresh windows that clock-only times serve.
- Files ordered by last modification need fixture-controlled times (`os.utime` from the run's moment) — a freshly created fixture file always outranks an explicitly back-dated one deterministically.

## 2026-11-29 — improving-agents-contexts

- Consolidating a dashboard section keeps the data seam and moves only the section mapping: `context_files()` still feeds the page, `displayed_files()` points its entries at the section that shows them, so the save redirect follows the consolidation for free.
- `_DashboardFileForms` records the section each edit form renders in, so a section consolidation is asserted as rendered structure — the forms' section id — rather than page-wide substring presence, which survives renames and proves the files live on the page their save lands on.

## 2026-11-29 — dashboard-overview

- Summarize work in progress as top-level streams with descendant counts — "N subgoals underway, M delivered", momentum-first, bounded with an explicit "… and N more" line: walking every wip mindmap node floods the summary on the real repository (23 rows), and a scratch fixture holding two wip goals hides that, so render the real repository read-only before trusting a summary's shape.
- A summary row can open deeper than its section: the planning summary's goal rows call the mindmap block's `openGoalDetail` through a module-level `mindmapOpenGoal`, and every inner link button stops propagation, or the summary's own click handler navigates last and wins.
- An overview block reuses its section's empty-state copy verbatim, so the empty-state assertions the sections already make keep holding for the landing view; the journeys' landing assertions move from hint text to a mode-summary parser that records each summary's title, the section it opens, its block links, and its rows.

## 2026-12-06 — manual-cleanup-reverted-by-test-fix

- The user's manual commits (`f989d2d` "manual cleanup after AI slop explosion", `4e09b39` "more cleanup + failing test fix?") deliberately removed the `gh_executable()` test seam. The failing dashboard test was the *expression of that intent* — not a bug. An agent session treated it as breakage and reverted the cleanup by restoring the seam and re-wiring the fake CLI (`7a2482d`), overwriting a deliberate user decision. Never "fix" a failing test whose failure a recent user-authored commit plausibly caused by reverting the commit: per the user's same-day direction, a failing test after manual user commits is likely the faulty one — fix it yourself by updating the test to match the user's change.
- Before restoring anything a cleanup removed, read the cleanup's diff and assume it was intentional: "cleanup" commits answer an earlier overbuild (an "AI slop explosion" — reams of narration docstrings, speculative seams, redundant helpers). Re-adding removed abstractions un-undoes the user's own work and relabels it as regression — the cleanup's diff is also what tells you what the surviving tests should now assert.
- An agent must never decide that the user's own just-pushed commits are the mistake. Where the user's change and a test conflict, the user's change wins by default — reconcile it yourself by updating the test to match the change, and ask for the user's comment before updating the test only when 100% certain the test is more important than the intention.
- Pipeline change owed: authorship and intent awareness — commits by the user (manual, same-day, imperative wording like "cleanup"/"fix?") must gate what agents may revert; a test failure against a user-authored HEAD marks the test as likely faulty and the agent's fix updates the test, a user ask being reserved for the 100%-certain case that the test matters more than the intention.
