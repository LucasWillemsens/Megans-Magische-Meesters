# Dashboard usability lessons

## 2026-11-28 — Dashboard usability implementation

- Under Jinja2 `StrictUndefined`, macros do not inherit request context; pass required values such as CSRF tokens explicitly as macro arguments.
- Django's messages context processor overwrites a template context key named `messages`; use a distinct key such as `sessionMessages` for application data.
- Run live checks that query the application's local database through Django's test runner and an isolated test database, never against the development `db.sqlite3`.
- Dashboard artifact reads and writes resolve against `settings.WORKING_REPO`; validate paths against that configured repository and restrict writes to displayed existing files.
- The OpenCode session summary query uses SQLite JSON1 functions and window functions; it requires SQLite 3.25 or newer.
- Keep candidate reordering local to each `candidates.md`; it is distinct from roadmap ordering in `STEERING.md`.
- For session history, constrain lookup by both session ID and working-repository directory, and keep session data read-only.
