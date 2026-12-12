# Lessons — dashboard

## 2026-12-01 — Prompt routing and parked-question replies (PR #37)

- OpenCode's session-create API accepts an agent and title, while prompting an idle session resumes it by default; the dashboard can therefore support agent selection, optional titles, and replies to day-fresh sessions without extra server machinery.
- A parked-question queue is actionable when it links each question to its originating session and preselects that session in the reply form. Matching the stated question against the session's last message lets replies resume the session that asked.
- Detect parked and resolved markers independently per line, allowing multiple questions in one dated scratchpad section without one resolution hiding another; allow optional heading or list prefixes for scratchpad bullets.
- Verify the remote prompt flow end-to-end from rendered queue entry through reply delivery, including idle-session resume, and test that resolved markers and completed/done entries are excluded.
- → The `actionable-parked-question-queue-resumes-originating-session` candidate was withdrawn (2026-12-12, user decision): its substance is these lessons plus the shipped dashboard queue and the devops agent's parking convention — a rule describing one finished mechanism would add nothing enforceable. No versioned rule was added.

