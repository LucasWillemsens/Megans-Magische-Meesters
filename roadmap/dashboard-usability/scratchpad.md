## 2026-11-28 — planning

- Existing dashboard at `MMM/dashboard_views.py`, `MMM/dashboard_data.py`, `MMM/jinja2/MMM/dashboard.jinja2`, and `var/www/static/dashboard.{css,js}` is gated by feature flag and designated admin account. It shows roadmap and done descriptions separately, rules, contexts, agent definitions, local OpenCode session metadata/first prompt, and supports editing root `STEERING.md`.
- Dashboard local DB path is `~/.local/share/opencode/opencode.db`; database currently contains `session_v2` and `session_message` data queried read-only. Session message content is not yet exposed as history. Locally observed session store also has WAL/SHM files.
- Admin page is `MMM/jinja2/MMM/index.jinja2` at `MMM: index`; it does not currently link the dashboard.
- Existing repository has only one `scratchpad.md` and no `lessons.md` or `candidates.md` in roadmap/done/rules. Rule definitions live in `rules/*.md` with a root `rules.md` version log.
- Existing `roadmap/agent-loops/dashboard` covers a different agent-loop dashboard scope. This new area follows the requested dashboard-usability grouping and its five user-provided items.
- Resolved by the user: candidate order is written into each `candidates.md` file itself, independently per file; every displayed file is editable but existing files only (no create/delete); session rows initially show a bounded summary of agent-relevant text, while selecting a session loads complete history including all message types/parts. The precise tree controls remain open to implementation as long as the tree is accessible and shows source paths.

## 2026-11-28 — subgoal specifications

- Confirmed current implementation paths and behavior against commit `79ae5fb`: `MMM/dashboard_data.py`, `MMM/dashboard_views.py`, `MMM/jinja2/MMM/dashboard.jinja2`, `var/www/static/dashboard.js`, `var/www/static/dashboard.css`, `MMM/urls.py`, and `MMM/jinja2/MMM/index.jinja2`. Dashboard authorization is shared through `_dashboard_gate`; artifact reads/writes resolve through `settings.WORKING_REPO`.
- Refined all five subgoals around visible user outcomes. Kept them as independent leaves. The unified tree combines only roadmap/done; memory discovery covers `scratchpad.md`, `lessons.md`, and `candidates.md`; session data is local/read-only.
- Existing `roadmap/agent-loops/priority-ordering/description.txt` specifies a distinct contract: ordering roadmap goals in root `STEERING.md`, ignored/uncommitted. The new memory-priorities goal orders candidates and must not silently reuse that format.
- The user resolved the previously blocking product choices: candidate priorities are stored per `candidates.md`; all displayed files are editable, existing files only; session summaries are bounded/agent-text-focused, with complete all-parts history on selection.
- Existing broad test is `OrchestrationDashboardEndToEndTests.test_the_admin_reads_every_section_and_saves_a_steering_note` in `MMM/tests.py`; build work should extend/replace this as a single meaningful dashboard journey rather than add source-text assertions.

## 2026-11-28 — scaffolding migration decision

- The migration belongs under `refactor-parallel-project`, not `dashboard-usability`: the user chose two new repositories, and dashboard continuity is an acceptance criterion within the scaffolding-repository goal.
- Current dashboard data resolves through `settings.WORKING_REPO`; production injects `MMM_WORKING_REPO`. Update the deployment configuration to point at the canonical scaffolding checkout while retaining working-project session association.
- User confirmed `scripts/ci.py`, `scripts/update_roadmap.py`, CI tooling, `ci_fixes/`, root `opencode.json`, and `.opencode/` package metadata/dependencies are scaffolding. The generated README stays with the game repo.
- The user said `scripts/` is scaffolding except production necessity. `production.py` and `pr_environments.py` are Painted Pillars/MMM-specific deployment managers, and their gates need the game repository's `manage.py`, tests, static assets, and Django project. They cannot simply move into a reusable scaffolding repository without preserving a game-specific deployment integration; the new plan leaves ownership open pending the new repo/deployment decision.
- OpenCode's `~/.local/share/opencode/opencode.db` contains local session data and WAL/SHM files; link/query it through scaffolding tooling rather than versioning private database contents.
- User explicitly replaced the old in-repo parallel Django app with a fresh game repository. Refactor views, templates, and parity goals now apply to the fresh repo; feature parity remains separate from the dynamic-rules gameplay change.
- Remaining choices: repository names/remotes/locations; Git-history split/preservation; whether the game repo replaces the current paintedpillars.com deployment and where deployment managers live.

## 2026-11-28 — dashboard redesign planning

- Confirmed the current dashboard implementation is in `MMM/dashboard_data.py`, `MMM/dashboard_views.py`, `MMM/jinja2/MMM/dashboard.jinja2`, `MMM/jinja2/MMM/dashboard_session.jinja2`, and `var/www/static/dashboard.{css,js}`. Current landing section is Project tree; candidate drag/drop is under Memory and nested file disclosure. Session history and all displayed-file editing already have separate flows.
- Existing `dashboard_data.project_tree()` provides roadmap/done hierarchy and description content; candidate ordering is already persisted per `candidates.md` via `save_candidate_order()`. Existing `displayed_files()` is the allowlist for editing existing displayed repo files; local session data stays read-only.
- Added three redesign leaves for overview, candidate-priorities top-level presentation, and roadmap/done mindmap. Existing independent file-editing and session-history contracts remain in place.
- User choices needed before the overview and mindmap details can be finalized: exact overview counts/status; whether nested tree remains or is superseded; the source of mindmap priority colors; and the measure of goal size. Existing `roadmap/agent-loops/priority-ordering` governs root `STEERING.md` goal order, not node colors, and should not be presumed to supply that mapping.
- Existing broad journey is `OrchestrationDashboardEndToEndTests` in `MMM/tests.py`; once UX choices are resolved, adapt it to verify overview, top-level candidate reorder persistence, mindmap navigation/inspection, file save, and session history rather than adding scattered narrow tests.

## 2026-11-28 — dashboard redesign decisions

- User resolved overview scope: the landing view is information-light navigation only; do not add proposed counts/status panels.
- User confirmed the nested project tree remains. Mindmap node selection navigates to the tree and auto-opens the corresponding element.
- Mindmap goal priority is a new feature: users drag goals into an order, and that order drives node colors. Existing `roadmap/agent-loops/priority-ordering` stores roadmap goal order in root `STEERING.md`; the current information does not establish whether its format supports the mindmap's complete ordering across roadmap and done, so decide compatibility before implementation rather than introducing overlapping sources silently.
- Node size is descendant count by default and can be overridden by an annotation in a goal's `description.txt`. Annotation syntax/range is not yet specified; identify as a blocking contract decision before build.

## 2026-11-29 — dashboard mindmap contracts resolved

- User confirmed goal priorities must not be stored in root `STEERING.md`, because it is shared agent guidance. Drag reordering persists by rewriting subgoal entry order in existing level-1 goal/area `description.txt` files; `done/` follows the same per-root hierarchy and parent-description ordering convention.
- Specified size annotation as a standalone `size: N` line with positive base-10 integer N, whitespace trimmed. It may appear anywhere in the description and is omitted from rendered prose. Missing, malformed, non-positive, or duplicate annotations fall back to descendant count.
- Updated the file-editing spec to explicitly include existing level-1 descriptions reordered by the mindmap, consistent with existing-files-only writes. Updated candidate-priority wording to distinguish candidate order, mindmap goal order, and shared STEERING guidance.
- The dashboard mindmap specification now has no remaining user decisions blocking implementation.

## 2026-11-29 — dashboard mindmap browser-DOM fix and tree filter

- User report: the mindmap "breaks when used" (layout wrong, goals misplaced/duplicated/missing) and the project tree should be easier to use. Root causes found by rendering the real repo page and parsing it browser-faithfully:
- Template bug (primary): the mindmap node's `style` attribute never closed its quote (`style="--node-scale: 1.28;>`), so a browser tokenizer swallowed every node's label span into attribute soup — 189 of 191 real-repo nodes rendered as blank pills. Python's lenient html.parser hides this class of corruption, which is why the server-side walker tests passed.
- JS bug 2: the initial nav block calls `showSection('mindmap')` before the mindmap block assigns `mindmapEnsureLayout`, so opening the page directly on `#mindmap` — the redirect target of every drag save — skipped the layout entirely and left the flattened nodes as an inline jumble with no edges.
- JS bug 3: dragover moved the node in the DOM but laid out from the stale `nodeChildren` arrays, so drags were visually dead; only the reload after save showed the new order.
- Fixes: quote closed inside the scale conditional in `dashboard.jinja2`; the mindmap block now lays out at the end when the mindmap section is already the active one; dragover rebuilds the parent's children array from DOM order (`nodesUnderParent`), shared with the save's order derivation.
- Project tree usability: live text filter (`input[type=search]`) that hides non-matching leaves, opens matches with their areas, reports a live match count or "No descriptions match.", clears when a mindmap node is selected so its goal is revealed; every directory summary now shows its entry count.
- Verification: new broad journey `test_the_mindmap_renders_laid_out_and_drag_saved_through_a_browser_dom` renders the scratch repo, parses the page with a new browser-faithful tokenizer `_BrowserDom` (quote-aware attribute scanning), asserts the browser tree equals the server's intended mindmap with labels, runs the real `dashboard.js` in a node DOM-stub harness (layout, no overlaps, parent centering, filter, click-through, drag → captured form post), then POSTs the captured order through `saveGoalOrder` and asserts the file round-trip and color swap. Each of the three fixes was proven individually by reverting only its file/line and watching the corresponding assertion fail. Also ran read-only against the real repo page: 191/191 labels, layout, filter, and drag all pass; the harness captures but never posts, so no real-repo file is touched.
- Discovery: the uncommitted `roadmap/agent-loops/description.txt` change is itself a mindmap drag-save permutation from the user's session — evidence the save path fired on the real repo; left untouched per instructions.
- Full suite (251 tests) and `manage.py check` pass.

## 2026-11-29 — dashboard modes planning

- **State:** Updated dashboard overview, roadmap mindmap, candidate-priorities, memory, and session-history descriptions; added separate mindmap selection/deletion and Agents/Contexts consolidation goals.
- **Discovered:** Existing dashboard already has a unified tree/mindmap, candidate ordering, session summaries/history, memory-file discovery, and separate Rules, Contexts, Agents, Sessions, and Steering sections.
- **Decided:** Reuse existing goals where their subject overlaps; keep independently buildable mindmap deletion and Agents/Contexts consolidation separate. Preserve existing editing and repository-scoped, read-only history contracts.
- **Next:** Resolve deletion effect, current-planning priority marking, session-goal matching/window, done session-ID format and fallback ordering, and the detail level of each mode's overview summary.

## 2026-11-29 — memory-and-candidate-priorities build

- **State:** Implemented and verified; full suite (251 tests) and `manage.py check` pass; real-repo read shows the 10 done root goals ordered by file recency, their descriptions now editable through the memory section.
- **Built:** `done_items()` in `MMM/dashboard_data.py` — every level-1 `done/` directory carrying a description.txt, its valid standalone `Sessions:` line parsed (comma-separated ids), ids resolved through the shared read-only session DB within the working repository, items with recorded sessions newest-session-first and the rest by their files' newest mtime; the memory section of `MMM/jinja2/MMM/dashboard.jinja2` leads with these items (session links, prose with the line stripped, `file_edit_form` so the line edits through the ordinary save), ladder files follow under their own heading; done root descriptions joined `displayed_files()` as memory-section files, so `saveFile` accepts them and a delivered subgoal's description (level-2, displayed nowhere) stays the rejection case.
- **Decided:** one attribution line only (duplicate/empty lines stay visible as prose, mirroring `size: N`); unresolvable ids drop silently into the mtime group; done session stamps carry month-day-clock because past work reaches beyond the day; a done root without a description renders no item (nothing to show or edit).
- **Next:** The real `done/` descriptions carry no `Sessions:` lines yet — populating them is now a dashboard edit (open the item's edit form, add `Sessions: <id>,<id>`); until then every real item orders by file recency.
