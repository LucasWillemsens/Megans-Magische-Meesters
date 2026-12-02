# Lessons — agent-loops

## 2026-12-02 — Documentation comments in agent-loop scripts (PR #37)

- Docstrings can become narrative comments when code-comment guidance is silent on docstrings: if a name cannot convey the information, keep documentation to one or two lines; document script usage in companion `.md` files, not docstrings. PR #37 cleanup commits e65d41c, e41d2d7, b9f48d8, and fe826c3 removed extensive narrative docstrings and comments from `MMM/opencode_server.py`, `scripts/session_report.py`, `scripts/pr_environments.py`, and `scripts/production.py`.
- → The `docstrings-and-comments-share-one-concise-rule` candidate is resolved by implementing this lesson: the `coding` skill's "Comments and docstrings" section now extends the no-comment rule to docstrings, and the `deployment` skill's source-of-truth paragraph states that usage and docs live in the companion `.md` files, never as script docstrings or comments — no versioned rule was added.
