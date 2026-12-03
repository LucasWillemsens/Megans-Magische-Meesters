# Lessons — decisions-and-critic

## 2026-12-01 — Remote agent decisions and independent review

- Independence in a critic review can come from process boundaries rather than a different model family: use a fresh, read-only subagent with no subagent grant or shared session context, and constrain each invocation to one proposal and a single disposition.
- A dashboard prompt that names a goal's delivery can authorize the work through opening a PR while leaving merge as the user's gate; carry the decision, rejected alternatives, and critic disposition into the PR description.
- When a prompt is too vague to execute without inventing product direction, preserve the unresolved question as an explicit `Parked question:` line in the goal scratchpad or `roadmap/ideas.md`; resolving it rewrites that same line as `Resolved question: <decision>`.

