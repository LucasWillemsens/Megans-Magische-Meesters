## Strictness
2

## Scope
repo wide

## Description
User-authored commits express intent, and an agent never decides the user's own recent commits are the mistake: authorship and intent awareness gates what may be reverted. Commits authored outside agent sessions — a git author other than the agent's own configured identity, `git config user.name` — are deliberate, especially when recent, manual, and imperatively worded like "cleanup" or "fix?". Where such a commit and a test conflict, the user's change wins by default and the failing test is likely the faulty one, especially right after a manual user fix: the agent is allowed — encouraged — to fix the issue itself by updating the test to match the user's change. Read the user's commit diff first — it states what the test should now assert — and never resolve the conflict by reverting or restoring what the user's commit did, not even on a delegation prompt that names the fix: restoring what a cleanup removed un-undoes the user's own work and relabels a deliberate decision as regression. Only when the agent is 100% certain the test is more important than the user's intention does it ask for the user's comment before updating the test; short of that certainty it fixes the test itself and reports what it changed.

## Context
- The dashboard-usability goal's 2026-12-06 incident, lesson manual-cleanup-reverted-by-test-fix: the user's manual commits f989d2d "manual cleanup after AI slop explosion" and 4e09b39 "more cleanup + failing test fix?" deliberately removed the gh_executable() test seam, the failing dashboard test expressed that intent, and an agent session diagnosed it as breakage and reverted the cleanup by restoring the seam and re-wiring the fake CLI in 7a2482d — overwriting a deliberate user decision; the user's same-day direction then set the resolution: such a failing test is likely faulty, the agent fixes it itself by updating the test, and only a 100%-certain case that the test matters more than the intention asks for the user's comment first
