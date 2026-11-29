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
