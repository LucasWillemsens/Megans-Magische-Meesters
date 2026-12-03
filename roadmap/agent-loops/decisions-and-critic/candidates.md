# Rule candidates — decisions-and-critic

## independent-critic-review-by-structural-separation

- Pattern: A critic can provide independent challenge without model-family diversity when each review is a fresh, read-only subagent invocation with no subagent grant or shared session context, scoped to one proposal and a single disposition.
- Evidence: PR #37 — critic-approved reply-resume mechanism and the decisions-and-critic implementation.
- Proposed-rule: Consider documenting structural isolation and one-proposal scope as the independence contract for critic agents.

