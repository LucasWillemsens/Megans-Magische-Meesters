# Rule candidates — dashboard

## actionable-parked-question-queue-resumes-originating-session

- Pattern: A parked-question queue should link each question to the session that raised it and route a reply directly back to that session; marker detection and resolution should be per line.
- Evidence: PR #37 — dashboard prompt-form/questions-queue implementation; critic approved the reply-resume mechanism.
- Proposed-rule: Consider documenting session-linked question queues and per-line resolution as the expected pattern when dashboards surface parked agent questions.

