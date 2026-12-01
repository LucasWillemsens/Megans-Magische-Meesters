"""Gathers every artefact the orchestration dashboard shows: the planning
mindmap of roadmap goals and the completed subgoals of work-in-progress
goals, the rules, the repo's context files, the agent definitions, and
the OpenCode sessions this machine has recorded for the repository —
the listing carrying only the day-fresh ones, with the older recorded
sessions reachable through the control beside it, every goal's detail
view linking the sessions of the last week whose titles name that goal,
and the delivered root goals beneath done/ — the improving mode's
memory view — each carrying the sessions its own description's
'Sessions:' line attributes its delivery to, its items ordered by
those sessions' recency, its delivered subgoals nested collapsed inside
it, and the memory ladder files of the work beneath it placed under
the goal they belong to, a file whose goal no delivered root carries
left to the view's own trailing list. The improving page's idea
capture works on the same repository files: every idea the user
captured into the roadmap's own ideas.md, each stored as one '##
'-headed section the capture appends, listed back for later review.
The overview's mode summaries read from the same artefacts: the goals
in progress from the mindmap
the page already builds (wip_goals), each with its top subgoals in
their priority order, and the newest entry of the recently written
scratchpad and lessons files, the files ordered by their own recency
(recent_memory_entries). The operational page's parked-questions
queue reads the same ladder: every 'Parked question:' line of the
roadmap goals' scratchpads and the roadmap's own ideas.md — a decided
one rewritten 'Resolved question:' — each linking to the goal that
holds it and to the day-fresh session whose last message states it
(parked_questions).

Every read and every write resolve against the working repository that
settings.WORKING_REPO names, so a deployment can report on the canonical
working repository's live files — uncommitted work included — instead of
its own checkout: production passes that path through its deployment
environment, while local and PR deployments default to their own checkout.

This module is the repository-and-storage seam for dashboard data:
every function returns plain data shaped for the template. The live
OpenCode server's API has its own seam in opencode_server, which
shapes what the server answers the same way; the DB reads here stay
the record the dashboard falls back on, because they keep working
when no server answers.

The dashboard's writes — editing the root STEERING.md, capturing an
idea into the roadmap's own ideas.md, reordering a
candidates.md file's list, reordering the subgoal lines of a level-1
goal description or of the roadmap's own area listing, creating a new
goal beneath the roadmap root or a drilled-into goal, deleting the
selected roadmap goals from the plan, writing and clearing the
current-planning priority marks of rules and candidates, and saving
the edited content of any displayed file — live
here too, next to the reads, so every access to those files goes
through steering_path(), ideas_path(), _candidate_file_path(),
_goal_order_file_path(), _rule_file_path(), create_goal(),
delete_goals(), and displayed_files().
"""

import json
import re
import shutil
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from django.conf import settings
from django.utils.timezone import localtime

SESSION_LISTING_HOURS = 24

SESSION_LINK_DAYS = 7

SESSION_SUMMARY_EXCERPTS = 8

SESSION_SUMMARY_EXCERPT_CHARS = 320

SESSION_SUMMARY_CHARS = 640

MESSAGE_TEXT_CHARS = 4000

OVERVIEW_SUBGOALS = 10

OVERVIEW_MEMORY_ENTRIES = 6

MEMORY_ENTRY_CHARS = 200

MEMORY_ENTRY_FILES = ("scratchpad.md", "lessons.md")

PARKED_QUESTION_MARKER = re.compile(r"(?:#{1,6}\s*|[-*]\s*)?parked question:", re.IGNORECASE)

PROJECT_SOURCES = ("roadmap", "done")

MEMORY_FILE_NAMES = ("scratchpad.md", "lessons.md", "candidates.md")

SECTION_HEADING = "## "

PLANNING_PRIORITY_LINE = "priority: current"

PLANNING_PRIORITY_MARKER = re.compile(r"^priority:\s*current\s*$")

GOAL_ENTRY_LINE = re.compile(r"^- \[([ xX~])\]\s*(.+)$")

GOAL_NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")

SIZE_ANNOTATION_LINE = re.compile(r"^size:\s*(\S+)\s*$")

SESSIONS_ANNOTATION_LINE = re.compile(r"^Sessions:\s*(.*)$")

BASE10_DIGITS = re.compile(r"^[0-9]+$")

PRIORITY_FIRST_HUE = 12

PRIORITY_LAST_HUE = 235


def working_repo():
    return Path(settings.WORKING_REPO)


def steering_path():
    return working_repo() / "STEERING.md"


def steering_content():
    steering = steering_path()
    if not steering.exists():
        return ""
    return steering.read_text()


def save_steering(content):
    steering_path().write_text(content)


def ideas_path():
    return working_repo() / "roadmap" / "ideas.md"


def capture_idea(text):
    """Appends the posted idea to the roadmap's own ideas.md as one new
    '## '-headed section — the improving page's idea capture — the idea's
    first line the section's heading and its remaining lines the body, so
    the stored file carries the captured text verbatim; the file is
    created when the repository holds no captured ideas yet."""
    heading, _, body = text.partition("\n")
    ideas_file = ideas_path()
    ideas_file.parent.mkdir(exist_ok=True)
    content = ideas_file.read_text() if ideas_file.is_file() else ""
    if content and not content.endswith("\n"):
        content += "\n"
    ideas_file.write_text(
        content + f"## {heading}\n" + (body + "\n" if body else "")
    )


def save_candidate_order(relative_path, order_text):
    """Rewrites a displayed candidates.md file with its candidate sections
    in the posted order: each '## '-headed section moves as a whole, its
    text preserved verbatim, so the file's list order is the chosen
    priority order. Raises ValueError with a clear message when the posted
    path is not a displayed candidates.md file or the order does not match
    the file's current candidates."""
    file_path = _candidate_file_path(relative_path)
    preamble, candidates = _section_parts(file_path.read_text())
    order = _candidate_order(order_text)
    if sorted(order) != list(range(len(candidates))):
        raise ValueError("The candidate order does not match the file's current candidates.")
    file_path.write_text(preamble + "".join(candidates[index] for index in order))


def set_rule_planning_priority(relative_path, marked):
    """Brings the current-planning priority mark of the rule file the
    posted path names to the posted state: marking writes the
    standalone 'priority: current' line at the top of the rule's file,
    unmarking removes every such line, and a file already in the posted
    state is left untouched, byte for byte. Raises ValueError with a
    clear message when the posted path is not an existing rule file in
    rules/ — the root rules.md version log is a log, not a rule, so it
    is never markable."""
    file_path = _rule_file_path(relative_path)
    content = file_path.read_text()
    if marked == _has_planning_priority(content):
        return
    if marked:
        file_path.write_text(PLANNING_PRIORITY_LINE + "\n" + content)
        return
    file_path.write_text(
        "".join(
            line
            for line in content.splitlines(keepends=True)
            if not _is_planning_priority_line(line)
        )
    )


def set_candidate_planning_priority(relative_path, title, marked):
    """Brings the current-planning priority mark of the candidate the
    posted title names in the displayed candidates.md the posted path
    names to the posted state: marking writes the standalone
    'priority: current' line directly beneath the candidate's own
    heading, unmarking removes every such line of its section, and the
    file's preamble, its candidate order, and every other byte stay
    exactly where they were. Raises ValueError with a clear message
    when the posted path is not a displayed candidates.md, the file
    holds no candidate of the posted name, or two of its candidates
    share the name."""
    file_path = _candidate_file_path(relative_path)
    preamble, candidates = _section_parts(file_path.read_text())
    matching = [
        index for index, section in enumerate(candidates)
        if _section_title(section) == title
    ]
    if not matching:
        raise ValueError("The candidates.md holds no candidate with this name.")
    if len(matching) > 1:
        raise ValueError("The candidates.md holds more than one candidate with this name.")
    candidates[matching[0]] = _candidate_section_with_planning_priority(
        candidates[matching[0]], marked
    )
    file_path.write_text(preamble + "".join(candidates))


def save_goal_order(relative_path, order_text):
    """Rewrites a level-1 goal/area description.txt — or the roadmap's own
    description.txt, the listing the top-level areas drag reorders — so its
    subgoal-list lines name their goals in the posted order: each line moves
    as a whole — its status mark and its own prose travel with it — into the
    list position the posted order gives it, and every other line of the
    file stays exactly where it was. Raises ValueError with a clear
    message when the posted path is not an existing level-1
    description.txt beneath roadmap/ or done/, or the roadmap's own
    listing, or the posted order does not match the goal entries the file
    currently lists."""
    file_path = _goal_order_file_path(relative_path)
    lines = file_path.read_text().splitlines(keepends=True)
    child_by_name = _mindmap_child_by_name(_goal_listing_dirs(file_path.parent))
    entry_slots = _goal_entry_line_slots(lines, child_by_name)
    order = _posted_goal_order(order_text)
    if len(set(order)) != len(order) or sorted(order) != sorted(name for _, name in entry_slots):
        raise ValueError("The goal order does not match the goals the description currently lists.")
    entry_line_by_name = {name: lines[index] for index, name in entry_slots}
    reordered_lines = list(lines)
    for position, (index, _) in enumerate(entry_slots):
        reordered_lines[index] = entry_line_by_name[order[position]]
    file_path.write_text("".join(reordered_lines))


def create_goal(relative_parent, name):
    """Creates the posted goal beneath the posted parent — a new directory
    carrying its own empty description.txt, so the mindmap renders it and
    the sidebar edits it — and appends the subgoal-list line that lists it
    to the parent's own description.txt, creating that listing file when
    the parent is the roadmap root or a goal without a description, so the
    new goal joins the drag-ordered plan line beneath the goal it belongs
    to. Returns the repository-relative path of the new goal's
    description. Raises ValueError with a clear message when the parent is
    not the roadmap root or an existing goal directory beneath it, or the
    name is not one safe directory segment no sibling goal already
    carries."""
    repo = working_repo().resolve()
    parent_dir = (repo / relative_parent).resolve()
    if parent_dir != repo / "roadmap" and not (
        parent_dir.is_relative_to(repo / "roadmap") and parent_dir.is_dir()
    ):
        raise ValueError("A new goal can be created only beneath the roadmap or one of its goals.")
    if GOAL_NAME_PATTERN.match(name) is None:
        raise ValueError(
            "The goal name must be one word of letters, digits, dots, underscores,"
            " or hyphens, starting with a letter or digit."
        )
    goal_dir = parent_dir / name
    if goal_dir.exists():
        raise ValueError(f"A goal named {name} already exists beneath this parent.")
    goal_dir.mkdir()
    (goal_dir / "description.txt").write_text("")
    listing = _read_description(parent_dir)
    if listing and not listing.endswith("\n"):
        listing += "\n"
    (parent_dir / "description.txt").write_text(listing + f"- [ ] {name}\n")
    return (goal_dir / "description.txt").relative_to(repo).as_posix()


def delete_goals(paths_text):
    """Removes the roadmap goal directories the posted selection names —
    each with every file beneath it, subgoals included — and with them
    every subgoal-list line that names one of them in the description
    that lists it, so a deleted goal leaves the roadmap entirely: a goal
    that also exists under done/ loses only its roadmap copy and keeps
    its delivered record. Raises ValueError with a clear message when
    the selection names no goal or a path that is not an existing
    directory beneath roadmap/, and refuses the whole selection then —
    nothing is deleted unless every posted path is deletable."""
    repo = working_repo().resolve()
    paths = _posted_goal_paths(paths_text)
    if not paths:
        raise ValueError("The deletion names no goals.")
    goal_dirs = []
    for relative in paths:
        goal_dir = (repo / relative).resolve()
        if not goal_dir.is_relative_to(repo):
            raise ValueError("Only goals inside the working repository can be deleted.")
        parts = goal_dir.relative_to(repo).parts
        if len(parts) < 2 or parts[0] != "roadmap" or not goal_dir.is_dir():
            raise ValueError(f"{relative} is not a roadmap goal directory.")
        goal_dirs.append(goal_dir)
    unique_goal_dirs = set(goal_dirs)
    for goal_dir in sorted(unique_goal_dirs, key=lambda directory: len(directory.parts)):
        if goal_dir.exists():
            shutil.rmtree(goal_dir)
    for goal_dir in unique_goal_dirs:
        listing = _listing_description(goal_dir, repo)
        if listing is not None and listing.is_file():
            _remove_goal_entry_lines(listing, goal_dir.name)


def displayed_files():
    """Every repository file the dashboard displays as an editable
    artefact, each mapped to the section that shows it: the mindmap
    goals' description files, the memory-ladder files, the delivered
    done root goals' description files, the rules, and the agents
    view's agent definitions and context files. OpenCode session
    data is this machine's local storage, not a repository file, so
    it stays out and read-only. This mapping is the save flow's
    allowlist: only its keys can be written."""
    files = {}
    for detail in mindmap()["details"].values():
        if detail["descriptionPath"] is not None:
            files[detail["descriptionPath"]] = "mindmap"
    for entry in memory_files():
        files[entry["path"]] = "memory"
    for item in done_items():
        files[item["descriptionPath"]] = "memory"
    for entry in rules_files():
        files[entry["path"]] = "rules"
    for entry in context_files() + agent_definitions():
        files[entry["path"]] = "agents"
    return files


def save_file(relative_path, content):
    """Writes the posted content into the displayed file the posted path
    names and returns the dashboard section that shows the file. Raises
    ValueError with a clear message when the posted path is not an
    existing displayed file, so a save reaches neither files outside the
    working repository nor repository files the dashboard does not show,
    and can create or delete nothing."""
    displayed = displayed_files()
    repo = working_repo().resolve()
    file_path = (repo / relative_path).resolve()
    if not file_path.is_relative_to(repo):
        raise ValueError("Only files inside the working repository can be saved.")
    posted_path = file_path.relative_to(repo).as_posix()
    if not file_path.is_file():
        raise ValueError(
            "The dashboard saves only files that already exist; it cannot create files."
        )
    if posted_path not in displayed:
        raise ValueError("Only the files the dashboard displays can be saved.")
    file_path.write_text(content)
    return displayed[posted_path]


def opencode_db_path():
    return Path.home() / ".local/share/opencode/opencode.db"


def mindmap():
    """The planning mindmap: one top-level node per level-1 roadmap area,
    the areas in the priority order the roadmap's own description.txt
    lists them — an area the listing does not name follows the listed
    ones, in name order — then one node per goal description beneath it,
    each node's children in the priority order the subgoal lines in the
    node's own description.txt give them — a child the description does
    not list follows the listed ones, in name order. A goal that also
    exists under done/ is work in progress, and the goals delivered
    beneath its done counterpart — directories there that no roadmap goal
    of the same name covers — hang beneath it as completed subgoals, so
    the map shows the roadmap together with the finished pieces of the
    goals being worked on, and never a roadmap/ or done/ root node. Every
    node carries its repository-relative path, the description the
    mindmap's sidebar shows, its state, and its descendant count; its
    size, that count unless the description's valid standalone 'size: N'
    line overrides it; the color its priority position paints it; whether
    the user can drag it into a new saved order, which an area listed in
    the roadmap's own description or a level-1 goal description's own
    list makes possible; and whether the user can mark it for deletion,
    which only a roadmap goal is — a delivered subgoal is history the
    plan cannot delete. The map also carries the depth levels its goals
    reach, the options its level selector offers."""
    repo = working_repo()
    roots = []
    details = {}
    roadmap_root = repo / "roadmap"
    if roadmap_root.is_dir():
        area_dirs = [child for child in sorted(roadmap_root.iterdir()) if child.is_dir()]
        area_by_name = _mindmap_child_by_name(area_dirs)
        entry_slots = _goal_entry_line_slots(
            _read_description(roadmap_root).splitlines(keepends=True), area_by_name
        )
        listed_names = {name for _, name in entry_slots}
        for priority, (_, name) in enumerate(entry_slots):
            root = _mindmap_node(area_by_name[name], repo, details)
            root["priority"] = priority
            root["color"] = _priority_color(priority, len(entry_slots))
            if len(entry_slots) >= 2:
                root["orderable"] = True
                root["orderPath"] = "roadmap/description.txt"
            roots.append(root)
        for area_dir in area_dirs:
            if area_dir.name not in listed_names:
                roots.append(_mindmap_node(area_dir, repo, details))
    return {
        "roots": roots,
        "details": details,
        "levels": list(range(1, max(_mindmap_max_depth(roots), 1) + 1)),
    }


def wip_goals(mindmap):
    """The overview's goals in progress — the planning summary's whole
    content: every top-level mindmap node whose done counterpart exists,
    in the priority order the map already gives the areas, each carrying
    the color its priority position paints it and its first subgoals in
    the priority order the map gives them — a subgoal the listing
    description omits and one already delivered among them, carrying
    their state beside the color their own priority position paints
    them. The mindmap already read every goal's state, so this walks
    its nodes and reads nothing again."""
    goals = []
    for root in mindmap["roots"]:
        if root["state"] != "wip":
            continue
        goals.append(
            {
                "name": root["name"],
                "path": root["path"],
                "color": root["color"],
                "subgoals": [
                    {
                        "name": child["name"],
                        "path": child["path"],
                        "state": child["state"],
                        "color": child["color"],
                    }
                    for child in root["children"][:OVERVIEW_SUBGOALS]
                ],
            }
        )
    return goals


def memory_files():
    """The memory-ladder files beneath the roadmap and done roots: each
    goal's scratchpad.md, its area's lessons.md, and its candidates.md,
    every file with its repository-relative path and contents. A
    candidates.md file carries its candidate entries in file order — the
    priority order the dashboard lets the user change, per file."""
    repo = working_repo()
    files = []
    for source in PROJECT_SOURCES:
        source_root = repo / source
        if not source_root.exists():
            continue
        for path in sorted(source_root.rglob("*.md")):
            if path.name in MEMORY_FILE_NAMES:
                files.append(_memory_entry(path, repo))
    return files


def recent_memory_entries(limit=OVERVIEW_MEMORY_ENTRIES):
    """The newest entry of the most recently written memory ladder files
    — the improving mode's overview summary: every scratchpad.md and
    lessons.md beneath roadmap/ and done/ contributes its last '## '
    section — the newest, because the ladder appends — as one excerpt
    of at most MEMORY_ENTRY_CHARS characters, the files ordered by
    their own last modification, newest first, each with its
    repository-relative path, so the user sees at a glance what the
    agents recently ran into and how they keep their notes. A file
    that holds no such section yet contributes nothing."""
    repo = working_repo()
    entries = []
    for source in PROJECT_SOURCES:
        source_root = repo / source
        if not source_root.exists():
            continue
        for name in MEMORY_ENTRY_FILES:
            for path in sorted(source_root.rglob(name)):
                section = _newest_memory_section(path.read_text())
                if section is not None:
                    entries.append(
                        (
                            path.stat().st_mtime,
                            path.relative_to(repo).as_posix(),
                            section,
                        )
                    )
    entries.sort(key=lambda entry: (-entry[0], entry[1]))
    return [
        {"excerpt": _bounded_text(section, MEMORY_ENTRY_CHARS), "path": path}
        for _, path, section in entries[:limit]
    ]


def parked_questions(max_age_hours=SESSION_LISTING_HOURS):
    """The parked agent questions the operational page's queue lists:
    every line a roadmap goal's scratchpad — or the roadmap's own
    ideas.md, where a prompt that names no goal context parks — opens
    with the 'Parked question:' marker, the line the devops agent
    leaves when a prompt is too vague to interpret, each verbatim and
    bounded with the repository-relative path of the file and the goal
    that holds it, so every row links to the goal the question
    belongs to and an ideas row links none. A question once decided
    is rewritten 'Resolved question:' and stops matching, and the
    files order themselves by their own recency, newest first, each
    one's parked lines in the file's own order. Every parked line also
    carries the day-fresh session whose last message states its
    question — the session that parked it, because the parking agent
    ends its turn on the question — identified and titled, so a reply
    sent to that session resumes it; a machine with no session storage
    or a question no day-fresh session states carries no session."""
    repo = working_repo()
    roadmap_root = repo / "roadmap"
    ideas_file = roadmap_root / "ideas.md"
    question_files = []
    if roadmap_root.is_dir():
        question_files.extend(sorted(roadmap_root.rglob("scratchpad.md")))
        if ideas_file.is_file():
            question_files.append(ideas_file)
    with _session_db() as connection:
        if connection is None:
            question_sessions = []
        else:
            question_sessions = _sessions_stating_questions(
                connection, _session_age_cutoff_ms(max_age_hours)
            )
    questions = []
    for path in question_files:
        for line in _parked_question_lines(path.read_text()):
            question_text = _stated_question_text(line)
            stating_session = next(
                (
                    session
                    for session in question_sessions
                    if question_text and question_text in session["lastMessageText"]
                ),
                None,
            )
            goal_path = None if path == ideas_file else path.parent.relative_to(repo).as_posix()
            questions.append(
                (
                    path.stat().st_mtime,
                    len(questions),
                    {
                        "text": _bounded_text(line, MEMORY_ENTRY_CHARS),
                        "path": path.relative_to(repo).as_posix(),
                        "goalPath": goal_path,
                        "goalName": goal_path.rsplit("/", 1)[-1] if goal_path else "",
                        "sessionId": stating_session["id"] if stating_session else "",
                        "sessionTitle": stating_session["title"] if stating_session else "",
                    },
                )
            )
    questions.sort(key=lambda question: (-question[0], question[1]))
    return [question for _, _, question in questions]


def done_items():
    """The delivered root goals the improving mode's memory view lists:
    every level-1 directory beneath done/ that carries a description.txt,
    each with its description — the raw text its always-editable field
    saves, so the 'Sessions:' attribution line stays editable through
    the same file save every displayed file uses — the
    sessions that line attributes the delivery to, comma-separated ids
    resolved from the working repository's recorded sessions, newest
    first, each opening its read-only history, its delivered subgoals —
    the goal directories beneath it, each nested collapsed inside its
    parent, in the order the parent description's own subgoal lines
    give them, the unlisted ones in name order after them — and the
    memory ladder files of the work beneath it, each placed under the
    goal it belongs to: a file beneath a delivered subgoal under that
    subgoal, a file of a goal only the roadmap still carries under the
    delivered root it was delivered beneath. An id this machine holds
    no recorded session of resolves to nothing. The items whose
    attributed sessions resolved come first, the most recent session
    first among them; the items without recorded sessions follow by
    their files' last modification time, newest first."""
    repo = working_repo()
    done_root = repo / "done"
    items = []
    for goal_dir in _done_root_dirs(done_root):
        description_file = goal_dir / "description.txt"
        content = description_file.read_text()
        annotated_sessions = _sessions_annotation(content)
        items.append(
            {
                "name": goal_dir.name,
                "path": goal_dir.relative_to(repo).as_posix(),
                "descriptionPath": description_file.relative_to(repo).as_posix(),
                "content": content,
                "annotatedSessions": annotated_sessions or [],
                "newestFileTime": _newest_file_time(goal_dir),
                "subgoals": [
                    _done_subgoal(child, repo)
                    for child in _ordered_child_goal_dirs(goal_dir, content)
                ],
                "memoryFiles": [],
            }
        )
    item_by_path = {item["path"]: item for item in items}
    for entry in memory_files():
        entry_goal, entry_root = _memory_entry_done_goal(entry["path"])
        item = item_by_path.get(entry_root)
        if item is not None:
            _attach_memory_entry(item, entry_goal, entry)
    annotated_ids = {session_id for item in items for session_id in item["annotatedSessions"]}
    with _session_db() as connection:
        if connection is None or not annotated_ids:
            recorded = {}
        else:
            recorded = _recorded_sessions_by_id(connection, annotated_ids)
    for item in items:
        item_sessions = sorted(
            (recorded[session_id] for session_id in item["annotatedSessions"] if session_id in recorded),
            key=lambda brief: brief["updatedMs"],
            reverse=True,
        )
        item["sessions"] = [
            {
                "id": brief["id"],
                "title": brief["title"],
                "time": _done_session_stamp(brief["updatedMs"]),
            }
            for brief in item_sessions
        ]
        item["newestSessionMs"] = item_sessions[0]["updatedMs"] if item_sessions else 0
    items.sort(key=_done_item_order_key)
    return items


def unplaced_memory_files():
    """The memory ladder files the memory view lists after its done items:
    every entry whose goal — itself or its done counterpart — belongs to
    no delivered root goal, because a goal still only planned keeps its
    ladder files outside the done work until delivery."""
    repo = working_repo()
    item_paths = {
        goal_dir.relative_to(repo).as_posix()
        for goal_dir in _done_root_dirs(repo / "done")
    }
    return [
        entry
        for entry in memory_files()
        if _memory_entry_done_goal(entry["path"])[1] not in item_paths
    ]


def candidate_files():
    """The candidates.md memory files — the priority lists the dashboard's
    candidate-priorities section shows: each with its repository-relative
    path and its candidate entries in file order, the priority order the
    section's reorder writes back through save_candidate_order."""
    return [entry for entry in memory_files() if entry["kind"] == "candidates"]


def ideas():
    """The captured ideas the improving page lists beneath its capture
    form: every '## '-headed section of the roadmap's own ideas.md, in
    file order — the newest last, because the capture appends — each as
    the heading text and the body it stored. A repository that holds no
    ideas file yet has captured no ideas."""
    ideas_file = ideas_path()
    if not ideas_file.is_file():
        return []
    _, sections = _section_parts(ideas_file.read_text())
    return [
        {"title": _section_title(section), "body": section.partition("\n")[2]}
        for section in sections
    ]


def planning_priorities():
    """The rules and rule candidates marked as needing extra attention
    for the current planning — the planning mode's top priorities: every
    rule file in rules/ whose standalone 'priority: current' line marks
    it, then every marked candidate section of every displayed
    candidates.md, each with the repository path of the file that
    carries the mark. Distinct from the rules and candidates views,
    which show every item, this view shows only the marked ones."""
    rules = [
        {"name": entry["name"], "path": entry["path"]}
        for entry in rules_files()
        if entry["markable"] and entry["planningPriority"]
    ]
    candidates = []
    for file in candidate_files():
        for entry in file["candidates"]:
            if entry["planningPriority"]:
                candidates.append(
                    {"title": entry["title"], "path": file["path"], "body": entry["body"]}
                )
    return {"rules": rules, "candidates": candidates}


def rules_files():
    """The rule files the dashboard shows — the rules.md version log
    first, then every rule in rules/ — each rule carrying whether the
    dashboard lets the user mark it as a current-planning priority,
    which the version log never is, and whether its file's standalone
    'priority: current' line marks it as one."""
    repo = working_repo()
    entries = _file_entries(
        [("rules.md", repo / "rules.md")]
        + [(f"rules/{rule.name}", rule) for rule in sorted((repo / "rules").glob("*.md"))],
        repo,
    )
    for entry in entries:
        entry["markable"] = entry["path"].startswith("rules/")
        entry["planningPriority"] = entry["markable"] and _has_planning_priority(
            entry["content"]
        )
    return entries


def context_files():
    repo = working_repo()
    return _file_entries(
        [
            ("AGENTS.md", repo / "AGENTS.md"),
            ("STEERING.md", steering_path()),
        ],
        repo,
    )


def agent_definitions():
    repo = working_repo()
    agents_dir = repo / ".opencode" / "agents"
    return _file_entries(
        [(agent.stem, agent) for agent in sorted(agents_dir.glob("*.md"))], repo
    )


def opencode_sessions(max_age_hours=SESSION_LISTING_HOURS):
    """Read the sessions OpenCode stored on disk for the working
    repository, newest first, straight from its local database file —
    only the sessions updated within the given age, so the dashboard's
    initial listing loads nothing older than a day, and passing no age
    at all reads every recorded session the control beside the listing
    widens it to. Each one carries a bounded summary of its
    agent-relevant text — the user prompts and the assistant's text
    replies, never the tool or internal parts between them."""
    with _session_db() as connection:
        if connection is None:
            return []
        cutoff_ms = _session_age_cutoff_ms(max_age_hours)
        sessions = _session_briefs(connection, cutoff_ms)
        summary_excerpts = _summary_excerpts(connection, cutoff_ms)
    for session in sessions:
        session["summary"] = _session_summary(summary_excerpts.get(session["id"], []))
    return sessions


def has_older_sessions(max_age_hours=SESSION_LISTING_HOURS):
    """Whether the working repository holds any session older than the
    given age — the listing's control to the older sessions shows only
    when it has older sessions to show."""
    with _session_db() as connection:
        if connection is None:
            return False
        row = connection.execute(
            "SELECT 1 FROM session_v2 WHERE directory = ? AND time_updated < ? LIMIT 1",
            (str(working_repo()), _session_age_cutoff_ms(max_age_hours)),
        ).fetchone()
    return row is not None


def details_with_recent_sessions(details):
    """The mindmap's goal details, each gaining the sessions that goal's
    view links to: every session of roughly the last week whose title
    contains the goal's slug — the directory name the goal's node shows
    — newest first, each as the link entry the sidebar renders: its id,
    its title, and the clock time it was last updated. A goal no recent
    session names keeps an empty list, so its view links nothing."""
    with _session_db() as connection:
        if connection is None:
            sessions = []
        else:
            sessions = _session_briefs(
                connection, _session_age_cutoff_ms(SESSION_LINK_DAYS * 24)
            )
    enriched_details = {}
    for path, detail in details.items():
        slug = detail["name"].lower()
        enriched_details[path] = {
            **detail,
            "sessions": [
                {
                    "id": session["id"],
                    "title": session["title"],
                    "time": _clock_time(session["timeUpdated"]),
                }
                for session in sessions
                if slug in session["title"].lower()
            ],
        }
    return enriched_details


def session_history(session_id):
    """The complete message history of one session the working repository
    lists — every message type and part, in message order — or None when
    the id names no session of that repository, so another repository's
    session cannot be opened. Read from the same local storage the
    listing reads; nothing here writes."""
    with _session_db() as connection:
        if connection is None:
            return None
        session_row = connection.execute(
            """
            SELECT id, title, agent, model, time_created, time_updated
            FROM session_v2
            WHERE id = ? AND directory = ?
            """,
            (session_id, str(working_repo())),
        ).fetchone()
        if session_row is None:
            return None
        message_rows = connection.execute(
            """
            SELECT type, data FROM session_message
            WHERE session_id = ?
            ORDER BY seq
            """,
            (session_id,),
        ).fetchall()
    return {
        "session": _session_brief(session_row, len(message_rows)),
        "messages": [_history_message(mtype, data) for mtype, data in message_rows],
    }


def _read_description(goal_dir):
    """The description a goal directory carries, or an empty text when
    it carries none — a source root without one stays a usable node."""
    description = goal_dir / "description.txt"
    if not description.is_file():
        return ""
    return description.read_text()


def _size_annotation(content):
    """The size a goal's own description annotates with a standalone
    'size: N' line — N a positive base-10 integer, the line's sole
    content besides whitespace — or None when the description carries
    no such line, carries several, or carries a value that is not a
    positive base-10 integer: those all fall back to the goal's
    descendant count."""
    annotated_values = []
    for line in content.splitlines():
        match = SIZE_ANNOTATION_LINE.match(line.strip())
        if match is not None:
            annotated_values.append(match.group(1))
    if len(annotated_values) != 1 or not BASE10_DIGITS.match(annotated_values[0]):
        return None
    value = int(annotated_values[0])
    if value < 1:
        return None
    return value


def _newest_memory_section(content):
    """The text of a memory ladder file's newest entry — its last '## '
    section, the heading's own marker dropped, everything else verbatim
    — or None when the file holds no such section yet."""
    lines = content.splitlines(keepends=True)
    section_start = None
    for index, line in enumerate(lines):
        if line.startswith("## "):
            section_start = index
    if section_start is None:
        return None
    return "".join(lines[section_start:]).replace("## ", "", 1)


def _parked_question_lines(content):
    """The lines of one memory file that park a question — each a line
    that opens with the 'Parked question:' marker, its heading or list
    marker aside — in the file's own order, verbatim; a question once
    decided is rewritten 'Resolved question:' and matches nothing."""
    return [
        line
        for line in content.splitlines()
        if PARKED_QUESTION_MARKER.match(line.strip()) is not None
    ]


def _stated_question_text(line):
    """The question one parked-question line states — the line's own
    text after its marker, whitespace collapsed and case folded, the
    form the parking session's last message ends with, so the queue
    can find that session whatever casing either statement carries."""
    stripped = line.strip()
    match = PARKED_QUESTION_MARKER.match(stripped)
    if match is None:
        return ""
    return _collapsed_text(stripped[match.end():]).casefold()


def _collapsed_text(text):
    """One text with every run of whitespace collapsed to a single
    space, so two statements of the same question match regardless of
    how either file kept its line breaks."""
    return " ".join(text.split())


def _sessions_annotation(content):
    """The session ids a done root's description attributes its delivery
    to — the comma-separated ids of its one standalone 'Sessions:' line,
    each id whitespace-trimmed — or None when the description carries no
    such line, carries more than one, or names no id: those are no valid
    attribution, and the lines stay part of the description's prose."""
    annotation_lines = [
        line
        for line in content.splitlines()
        if SESSIONS_ANNOTATION_LINE.match(line.strip()) is not None
    ]
    if len(annotation_lines) != 1:
        return None
    session_ids = [
        session_id.strip()
        for session_id in SESSIONS_ANNOTATION_LINE.match(annotation_lines[0].strip()).group(1).split(",")
        if session_id.strip()
    ]
    return session_ids or None


def _newest_file_time(goal_dir):
    """When a goal's files were last modified: the newest modification
    time among them — the measure the memory view orders its done items
    without recorded sessions by."""
    return max(path.stat().st_mtime for path in goal_dir.rglob("*") if path.is_file())


def _done_item_order_key(item):
    """Where one done item sits in the memory view's order: the items
    whose attributed sessions this machine recorded come first, their
    newest recorded session first, and the items without recorded
    sessions follow by their files' last modification time, newest
    first, the name breaking the last tie so the order stays whole."""
    if item["sessions"]:
        return (0, -item["newestSessionMs"], -item["newestFileTime"], item["name"])
    return (1, 0, -item["newestFileTime"], item["name"])


def _done_root_dirs(done_root):
    """The level-1 directories beneath done/ that carry a description.txt —
    the delivered root goals the memory view lists; a directory without
    a description is no delivered root, and its subtree nothing the
    view shows."""
    if not done_root.is_dir():
        return []
    return [
        goal_dir
        for goal_dir in sorted(done_root.iterdir())
        if goal_dir.is_dir() and (goal_dir / "description.txt").is_file()
    ]


def _ordered_child_goal_dirs(goal_dir, content):
    """The child goal directories hanging directly beneath one goal, in
    the order its own description's subgoal lines give them — the
    unlisted ones in name order after them, and a directory without its
    own description no goal itself, its goals spliced into this list
    one level up, so every delivered subgoal reaches a place in its
    parent's tree."""
    child_dirs = _mindmap_child_dirs(goal_dir)
    child_by_name = _mindmap_child_by_name(child_dirs)
    entry_slots = _goal_entry_line_slots(content.splitlines(keepends=True), child_by_name)
    listed_paths = {child_by_name[name] for _, name in entry_slots}
    ordered = [child_by_name[name] for _, name in entry_slots]
    ordered.extend(sorted(path for path in child_dirs if path not in listed_paths))
    return ordered


def _done_subgoal(goal_dir, repo):
    """One delivered subgoal nested in a done item's tree: its name, its
    repository-relative path, its description prose, and the same shape
    nested again for the subgoals delivered beneath it."""
    content = _read_description(goal_dir)
    return {
        "name": goal_dir.name,
        "path": goal_dir.relative_to(repo).as_posix(),
        "prose": content,
        "subgoals": [
            _done_subgoal(child, repo)
            for child in _ordered_child_goal_dirs(goal_dir, content)
        ],
        "memoryFiles": [],
    }


def _memory_entry_done_goal(entry_path):
    """The done-side goal a memory ladder file belongs to — the directory
    holding it, a roadmap-side goal mapped to the done counterpart every
    level-1 done item mirrors — and the delivered root goal beneath it,
    or no root when the file hangs beneath no goal directory at all."""
    goal_path = entry_path.rsplit("/", 1)[0]
    if goal_path.startswith("roadmap/"):
        goal_path = "done/" + goal_path[len("roadmap/"):]
    parts = goal_path.split("/")
    return goal_path, ("done/" + parts[1] if len(parts) > 1 else None)


def _attach_memory_entry(goal, entry_goal_path, entry):
    """Place one memory ladder file under the goal it belongs to: the
    deepest nested subgoal whose path carries the file's goal, or the
    delivered root itself when no nested subgoal does — a file of a
    goal only the roadmap still carries lands under the delivered root
    it was delivered beneath."""
    for subgoal in goal["subgoals"]:
        if entry_goal_path == subgoal["path"] or entry_goal_path.startswith(subgoal["path"] + "/"):
            _attach_memory_entry(subgoal, entry_goal_path, entry)
            return
    goal["memoryFiles"].append(entry)


def _goal_order_file_path(relative_path):
    """The working repository's level-1 description.txt a posted goal
    reorder targets — or the roadmap's own description.txt, the listing
    the top-level areas drag reorders: only an existing description.txt
    directly beneath the roadmap root or directly beneath a roadmap/ or
    done/ goal or area — exactly the level-1 files the dashboard
    displays beside the areas' own listing — is writable, so a posted
    path reaches neither files outside the repository, other depths of
    the tree, nor repository files the dashboard does not show."""
    repo = working_repo().resolve()
    file_path = (repo / relative_path).resolve()
    if not file_path.is_relative_to(repo):
        raise ValueError("Only files inside the working repository can be reordered.")
    parts = file_path.relative_to(repo).parts
    is_areas_listing = parts == ("roadmap", "description.txt")
    is_level_1_description = (
        len(parts) == 3 and parts[0] in PROJECT_SOURCES and parts[2] == "description.txt"
    )
    if not is_areas_listing and not is_level_1_description:
        raise ValueError(
            "Only the level-1 description.txt files beneath roadmap/ or done/,"
            " and the roadmap's own area listing, can be reordered."
        )
    if not file_path.exists():
        raise ValueError("The description.txt file does not exist in the working repository.")
    return file_path


def _goal_listing_dirs(goal_dir):
    """The goal directories one listing description can name: every direct
    subdirectory of the roadmap root — each one a mindmap root even
    without its own description — or, for any goal directory beneath, the
    child goals _mindmap_child_dirs splices beneath their nearest goal
    ancestor."""
    if goal_dir == working_repo().resolve() / "roadmap":
        return sorted(child for child in goal_dir.iterdir() if child.is_dir())
    return _mindmap_child_dirs(goal_dir)


def _goal_entry_name(line):
    """The child goal a description's subgoal-list line carries — a
    '- [ ] name' or '- [x] name' line, its name ending where the line's
    own prose after the em dash begins — or None for any other line."""
    match = GOAL_ENTRY_LINE.match(line.strip())
    if match is None:
        return None
    name = match.group(2).split(" —", 1)[0].strip()
    if "/" in name or name in (".", ".."):
        return None
    return name


def _goal_entry_line_slots(lines, child_dirs):
    """The subgoal-list lines of one description that name existing
    child goals — each line's index with the child name it carries, in
    file order; a later line naming the same child adds no second slot,
    and a line naming no existing child goal stays prose."""
    slots = []
    listed = set()
    for index, line in enumerate(lines):
        name = _goal_entry_name(line)
        if name is None or name in listed or name not in child_dirs:
            continue
        slots.append((index, name))
        listed.add(name)
    return slots


def _posted_goal_order(order_text):
    """The posted goal names, in the order they name."""
    return [name.strip() for name in order_text.split(",") if name.strip()]


def _posted_goal_paths(paths_text):
    """The posted goal paths, in the order they name."""
    return [path.strip() for path in paths_text.split(",") if path.strip()]


def _listing_description(goal_dir, repo):
    """The description.txt that lists one goal — the one its nearest
    ancestor directory beneath roadmap/ carries, the roadmap's own area
    listing included — or None when no ancestor carries one, because a
    level-1 area nothing lists is deleted without a list line to lose."""
    for ancestor in goal_dir.parents:
        if ancestor != repo / "roadmap" and not ancestor.is_relative_to(repo / "roadmap"):
            return None
        description = ancestor / "description.txt"
        if description.is_file():
            return description
    return None


def _remove_goal_entry_lines(description_file, goal_name):
    """Rewrites one description without the subgoal-list lines that name
    the given goal — the plan text losing the deleted goal with its
    directory — every other line preserved exactly."""
    lines = description_file.read_text().splitlines(keepends=True)
    description_file.write_text(
        "".join(line for line in lines if _goal_entry_name(line) != goal_name)
    )


def _mindmap_child_dirs(goal_dir):
    """The goal directories hanging directly beneath one mindmap node:
    the subdirectories that carry a description of their own, plus —
    spliced one level up, because they are no goal themselves — the same
    for a subdirectory that carries none, so every goal in the tree
    reaches a node in the map. The list keeps directory order, so two
    containers beneath one goal can each carry a goal of the same
    name."""
    children = []
    if not goal_dir.is_dir():
        return children
    for child in sorted(goal_dir.iterdir()):
        if not child.is_dir():
            continue
        if (child / "description.txt").is_file():
            children.append(child)
        else:
            children.extend(_mindmap_child_dirs(child))
    return children


def _mindmap_child_by_name(child_paths):
    """The child goal directories by name — the name a subgoal-list line
    carries — with a shallower directory winning when two containers
    share the name."""
    children = {}
    for child in child_paths:
        children.setdefault(child.name, child)
    return children


def _mindmap_node(goal_dir, repo, details, completed=False):
    """One mindmap node with its whole subtree: the goal directory's own
    description read once, its children built in priority order — the
    ones the description's subgoal lines list first, in line order,
    carrying their priority position's color and, under a level-1 goal
    with a list to save into, the drag that reorders them, then the
    unlisted ones in name order — and, for a roadmap goal that also
    exists under done/, the completed subgoals delivered beneath its
    done counterpart, in name order, after its roadmap goals. The node
    carries its state — completed for a delivered subgoal and its
    subtree, in progress for a roadmap goal with a done counterpart,
    planned for any other — and the description the mindmap's sidebar
    shows, recorded once in the flat details map; its size is its
    descendant count unless the description's valid 'size: N' line
    overrides it."""
    content = _read_description(goal_dir)
    description_file = goal_dir / "description.txt"
    description_path = (
        description_file.relative_to(repo).as_posix()
        if description_file.is_file()
        else None
    )
    node = {
        "name": goal_dir.name,
        "path": goal_dir.relative_to(repo).as_posix(),
        "children": [],
        "descendantCount": 0,
        "size": None,
        "scale": None,
        "priority": None,
        "color": None,
        "orderable": False,
        "orderPath": None,
        "deletable": goal_dir.is_relative_to(repo / "roadmap"),
        "state": "done" if completed else _goal_state(goal_dir, repo),
        "descriptionPath": description_path,
    }
    details[node["path"]] = {
        "name": node["name"],
        "state": node["state"],
        "descriptionPath": description_path,
        "content": content,
    }
    child_dirs = _mindmap_child_dirs(goal_dir)
    child_by_name = _mindmap_child_by_name(child_dirs)
    entry_slots = _goal_entry_line_slots(content.splitlines(keepends=True), child_by_name)
    listed_paths = {child_by_name[name] for _, name in entry_slots}
    parent_is_level_1 = node["path"].startswith("roadmap/") and len(node["path"].split("/")) == 2
    for priority, (_, name) in enumerate(entry_slots):
        child = _mindmap_node(child_by_name[name], repo, details)
        child["priority"] = priority
        child["color"] = _priority_color(priority, len(entry_slots))
        if parent_is_level_1 and len(entry_slots) >= 2:
            child["orderable"] = True
            child["orderPath"] = description_path
        node["children"].append(child)
        node["descendantCount"] += 1 + child["descendantCount"]
    for unlisted_dir in sorted(path for path in child_dirs if path not in listed_paths):
        child = _mindmap_node(unlisted_dir, repo, details)
        node["children"].append(child)
        node["descendantCount"] += 1 + child["descendantCount"]
    done_counterpart = _done_counterpart(goal_dir, repo)
    if done_counterpart is not None:
        attached_names = {child["name"] for child in node["children"]}
        for delivered_dir in _mindmap_child_dirs(done_counterpart):
            if delivered_dir.name in attached_names:
                continue
            child = _mindmap_node(delivered_dir, repo, details, completed=True)
            node["children"].append(child)
            node["descendantCount"] += 1 + child["descendantCount"]
    annotation = _size_annotation(content)
    node["size"] = annotation if annotation is not None else node["descendantCount"]
    node["scale"] = _node_scale(node["size"])
    return node


def _mindmap_max_depth(nodes):
    """The deepest level the given mindmap nodes reach — 0 for none — so
    the map's level selector offers exactly the depths that exist."""
    if not nodes:
        return 0
    return 1 + max(_mindmap_max_depth(node["children"]) for node in nodes)


def _goal_state(goal_dir, repo):
    """The planning state of a roadmap goal: in progress when its done
    counterpart exists — the repository's convention that a goal
    delivered but not yet accepted keeps directories under both roots —
    and planned otherwise."""
    if _done_counterpart(goal_dir, repo) is not None:
        return "wip"
    return "planned"


def _done_counterpart(goal_dir, repo):
    """The directory under done/ that mirrors one roadmap goal — the same
    relative path — or None when the goal has no done counterpart; a
    directory reached through done/ has none itself, so a delivered
    subgoal never attaches its own delivered subtree twice."""
    if not goal_dir.is_relative_to(repo / "roadmap"):
        return None
    counterpart = repo / "done" / goal_dir.relative_to(repo / "roadmap")
    if counterpart.is_dir():
        return counterpart
    return None


def _priority_color(priority, listed_count):
    """The color one priority position paints a goal: the hottest hue for
    the first goal, cooling step by step to the last."""
    hue = PRIORITY_FIRST_HUE + (
        (PRIORITY_LAST_HUE - PRIORITY_FIRST_HUE) * priority // max(listed_count - 1, 1)
    )
    return f"hsl({hue} 70% 50%)"


def _node_scale(size):
    """How big one goal's node renders for its size: a compact node for
    a single goal, growing with every descendant up to the largest."""
    return round(0.8 + 0.08 * min(size, 14), 2)


def _file_entries(named_paths, repo):
    entries = []
    for name, path in named_paths:
        if path.exists():
            entries.append(
                {
                    "name": name,
                    "path": path.relative_to(repo).as_posix(),
                    "content": path.read_text(),
                }
            )
    return entries


def _memory_entry(path, repo):
    entry = {
        "name": path.name,
        "path": path.relative_to(repo).as_posix(),
        "kind": path.stem,
        "content": path.read_text(),
    }
    if path.name == "candidates.md":
        preamble, candidates = _section_parts(entry["content"])
        entries = _candidate_entries(candidates)
        entry["preamble"] = preamble
        entry["candidates"] = entries
        entry["defaultOrder"] = ",".join(str(index) for index in range(len(entries)))
    return entry


def _candidate_file_path(relative_path):
    """The working repository's candidates.md a posted reorder targets:
    only an existing candidates.md beneath roadmap/ or done/ — exactly the
    files the dashboard displays — is writable, so a posted path reaches
    neither files outside the repository nor repository files the
    dashboard does not show."""
    repo = working_repo().resolve()
    file_path = (repo / relative_path).resolve()
    if not file_path.is_relative_to(repo) or file_path.name != "candidates.md":
        raise ValueError("Only the dashboard's displayed candidates.md files can be reordered.")
    if file_path.relative_to(repo).parts[0] not in PROJECT_SOURCES:
        raise ValueError("Only candidates.md files beneath roadmap/ or done/ can be reordered.")
    if not file_path.exists():
        raise ValueError("The candidates.md file does not exist in the working repository.")
    return file_path


def _rule_file_path(relative_path):
    """The working repository's rule file a posted priority mark
    targets: only an existing .md file directly inside rules/ — exactly
    the rule rows the dashboard shows, never the root rules.md version
    log — is markable, so a posted path reaches neither files outside
    the repository nor repository files the dashboard does not show."""
    repo = working_repo().resolve()
    file_path = (repo / relative_path).resolve()
    if not file_path.is_relative_to(repo):
        raise ValueError("Only files inside the working repository can be marked.")
    parts = file_path.relative_to(repo).parts
    if len(parts) != 2 or parts[0] != "rules" or not parts[1].endswith(".md"):
        raise ValueError(
            "Only the rule files in rules/ can be marked as current-planning priorities."
        )
    if not file_path.is_file():
        raise ValueError("The rule file does not exist in the working repository.")
    return file_path


def _section_parts(content):
    """A '## '-headed memory file — a candidates.md or the roadmap's own
    ideas.md — split into its preamble, every line before the first
    heading, and its verbatim sections, so reordering rewrites the file
    with only the section order changed and listing reads whole
    sections."""
    preamble = []
    sections = []
    section = None
    for line in content.splitlines(keepends=True):
        if line.startswith(SECTION_HEADING):
            if section is not None:
                sections.append("".join(section))
            section = [line]
        elif section is None:
            preamble.append(line)
        else:
            section.append(line)
    if section is not None:
        sections.append("".join(section))
    return "".join(preamble), sections


def _candidate_entries(candidate_sections):
    """The ordered candidate entries the dashboard lists: each section's
    heading text with its body lines verbatim, and whether the section
    carries the current-planning priority mark."""
    entries = []
    for section in candidate_sections:
        entries.append(
            {
                "title": _section_title(section),
                "body": section.partition("\n")[2],
                "planningPriority": _has_planning_priority(section),
            }
        )
    return entries


def _section_title(section):
    """The heading text one '## '-headed section carries."""
    heading = section.partition("\n")[0]
    return heading[len(SECTION_HEADING):].strip()


def _candidate_section_with_planning_priority(section, marked):
    """One candidate section with its current-planning priority mark
    brought to the posted state: marking writes the marker line
    directly beneath the section's own heading, unmarking drops every
    marker line of the section, and a section already in the posted
    state keeps every byte."""
    lines = section.splitlines(keepends=True)
    if marked == any(_is_planning_priority_line(line) for line in lines):
        return section
    if marked:
        heading = lines[0]
        if not heading.endswith("\n"):
            heading += "\n"
        return heading + PLANNING_PRIORITY_LINE + "\n" + "".join(lines[1:])
    return "".join(line for line in lines if not _is_planning_priority_line(line))


def _has_planning_priority(text):
    """Whether the text carries the mark a rule or candidate holds while
    it needs extra attention in the current planning: a standalone
    'priority: current' line."""
    return any(_is_planning_priority_line(line) for line in text.splitlines())


def _is_planning_priority_line(line):
    """Whether one line is the standalone current-planning priority
    mark: 'priority: current', whitespace trimmed, the line's sole
    content besides that whitespace."""
    return PLANNING_PRIORITY_MARKER.match(line.strip()) is not None


def _candidate_order(order_text):
    """The posted candidate positions as integers, in the order they name."""
    try:
        return [int(position) for position in order_text.split(",") if position != ""]
    except ValueError:
        raise ValueError("The candidate order must be comma-separated positions.")


def _epoch_datetime(epoch_ms):
    return datetime.fromtimestamp(epoch_ms / 1000, tz=timezone.utc)


def _model_name(model_json):
    if not model_json:
        return ""
    try:
        return json.loads(model_json).get("id", "")
    except ValueError:
        return model_json


@contextmanager
def _session_db():
    """OpenCode's local session database opened read-only — the one way
    every session read reaches it, so no read can ever write — or no
    connection at all when this machine holds no database."""
    db_path = opencode_db_path()
    connection = None
    if db_path.exists():
        connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        yield connection
    finally:
        if connection is not None:
            connection.close()


def _session_age_cutoff_ms(max_age_hours):
    """The epoch milliseconds before which a session counts as older
    than the given age, or None when every age is allowed."""
    if max_age_hours is None:
        return None
    return int(datetime.now(timezone.utc).timestamp() * 1000) - int(
        max_age_hours * 3600 * 1000
    )


def _session_age_filter(cutoff_ms):
    """The SQL fragment and its parameter that restrict a session query
    to the sessions updated after the cutoff epoch, or nothing at all
    when the cutoff allows every session."""
    if cutoff_ms is None:
        return "", ()
    return " AND time_updated >= ?", (cutoff_ms,)


def _session_briefs(connection, cutoff_ms):
    """The working repository's sessions as briefs, newest first, each
    with how many messages it holds — every session updated after the
    cutoff epoch, or every session of the repository when the cutoff
    allows all of them."""
    age_filter, age_parameters = _session_age_filter(cutoff_ms)
    session_rows = connection.execute(
        f"""
        SELECT id, title, agent, model, time_created, time_updated
        FROM session_v2
        WHERE directory = ?{age_filter}
        ORDER BY time_updated DESC
        """,
        (str(working_repo()), *age_parameters),
    ).fetchall()
    message_counts = dict(
        connection.execute(
            "SELECT session_id, COUNT(*) FROM session_message GROUP BY session_id"
        )
    )
    return [
        _session_brief(session_row, message_counts.get(session_row[0], 0))
        for session_row in session_rows
    ]


def _recorded_sessions_by_id(connection, session_ids):
    """The working repository's recorded sessions the given ids name, by
    id: each with its title and the epoch it was last updated. An id
    this machine holds no recorded session of this repository for — an
    unknown id, another repository's session — resolves to nothing."""
    ordered_ids = sorted(session_ids)
    rows = connection.execute(
        f"""
        SELECT id, title, time_updated FROM session_v2
        WHERE directory = ? AND id IN ({",".join("?" for _ in ordered_ids)})
        """,
        (str(working_repo()), *ordered_ids),
    ).fetchall()
    return {
        session_id: {
            "id": session_id,
            "title": title or "(untitled)",
            "updatedMs": updated_ms,
        }
        for session_id, title, updated_ms in rows
    }


def _sessions_stating_questions(connection, cutoff_ms):
    """The working repository's sessions updated after the cutoff epoch,
    newest first, each with its title and the case-folded text of its
    final message — the message the agent that parked a question ends
    its turn on, so a parked question finds the session that states it
    and a reply sent to that session resumes it. A session whose final
    message carries no text states nothing."""
    briefs = _session_briefs(connection, cutoff_ms)
    if not briefs:
        return []
    age_filter, age_parameters = _session_age_filter(cutoff_ms)
    message_rows = connection.execute(
        f"""
        SELECT sid, data FROM (
            SELECT m.session_id AS sid, m.data AS data,
                   ROW_NUMBER() OVER (
                       PARTITION BY m.session_id ORDER BY m.seq DESC
                   ) AS rn
            FROM session_message AS m
            WHERE m.session_id IN (SELECT id FROM session_v2 WHERE directory = ?{age_filter})
        )
        WHERE rn = 1
        """,
        (str(working_repo()), *age_parameters),
    ).fetchall()
    last_message_texts = {}
    for session_id, data in message_rows:
        payload = json.loads(data)
        text_pieces = [payload.get("text") or ""]
        for part in payload.get("content") or []:
            if isinstance(part, dict):
                text_pieces.append(part.get("text") or "")
        last_message_texts[session_id] = _collapsed_text("\n".join(text_pieces)).casefold()
    return [
        {
            "id": brief["id"],
            "title": brief["title"],
            "lastMessageText": last_message_texts.get(brief["id"], ""),
        }
        for brief in briefs
    ]


def _clock_time(moment):
    """The short clock time a linked session shows — the hour and minute
    of its local time, the only date detail the session views carry."""
    return localtime(moment).strftime("%H:%M")


def _done_session_stamp(epoch_ms):
    """The stamp a done item's session shows — month, day, and clock time
    of its local time — because a delivered goal's sessions reach back
    beyond the day, so the clock alone would not say when one ran."""
    return localtime(_epoch_datetime(epoch_ms)).strftime("%b %d %H:%M")


def _session_brief(session_row, message_count):
    """One session's identity as the dashboard shows it, from its stored
    row: id, title, agent, model, times, and how many messages it holds."""
    session_id, title, agent, model, created_ms, updated_ms = session_row
    return {
        "id": session_id,
        "shortId": session_id[:14],
        "title": title or "(untitled)",
        "agent": agent or "",
        "model": _model_name(model),
        "timeCreated": _epoch_datetime(created_ms),
        "timeUpdated": _epoch_datetime(updated_ms),
        "messageCount": message_count,
    }


def _summary_excerpts(connection, cutoff_ms):
    """Per session of the working repository updated after the cutoff
    epoch, its first agent-relevant text pieces in message order — each
    user prompt and each text reply of the assistant, none of the tool
    or internal parts — each piece already bounded, at most a handful
    per session, so however large the stored histories are, the listing
    ships little data."""
    age_filter, age_parameters = _session_age_filter(cutoff_ms)
    rows = connection.execute(
        f"""
        WITH pieces AS (
            SELECT m.session_id AS sid, m.seq AS seq, -1 AS part, m.type AS kind,
                   substr(json_extract(m.data, '$.text'), 1, {SESSION_SUMMARY_EXCERPT_CHARS}) AS excerpt
            FROM session_message AS m
            WHERE m.type = 'user'
              AND json_extract(m.data, '$.text') IS NOT NULL
              AND m.session_id IN (SELECT id FROM session_v2 WHERE directory = ?{age_filter})
            UNION ALL
            SELECT m.session_id, m.seq, je.key, 'assistant',
                   substr(json_extract(je.value, '$.text'), 1, {SESSION_SUMMARY_EXCERPT_CHARS})
            FROM session_message AS m, json_each(m.data, '$.content') AS je
            WHERE m.type = 'assistant'
              AND json_extract(je.value, '$.type') = 'text'
              AND m.session_id IN (SELECT id FROM session_v2 WHERE directory = ?{age_filter})
        )
        SELECT sid, kind, excerpt FROM (
            SELECT sid, kind, excerpt,
                   ROW_NUMBER() OVER (PARTITION BY sid ORDER BY seq, part) AS rn
            FROM pieces
        ) WHERE rn <= {SESSION_SUMMARY_EXCERPTS}
        """,
        (
            str(working_repo()),
            *age_parameters,
            str(working_repo()),
            *age_parameters,
        ),
    ).fetchall()
    excerpts = {}
    for session_id, kind, excerpt in rows:
        excerpts.setdefault(session_id, []).append((kind, excerpt))
    return excerpts


def _session_summary(excerpts):
    """One session's listing summary from its agent-relevant excerpts: a
    line per excerpt labelled by who wrote it, kept whole until the
    character bound, the cut marked so a longer history is evident."""
    lines = []
    used_chars = 0
    for kind, excerpt in excerpts:
        line = f"{kind}: {excerpt}"
        if len(excerpt) == SESSION_SUMMARY_EXCERPT_CHARS:
            line += "…"
        if used_chars + len(line) > SESSION_SUMMARY_CHARS:
            lines.append("…")
            break
        lines.append(line)
        used_chars += len(line) + 1
    return "\n".join(lines)


def _history_message(mtype, data):
    """One stored message as plain data for the history view: its type,
    when it was recorded, the agent identity it carries, and its whole
    meaningful payload — a prompt's or notice's text, an assistant
    message's every part including its tool calls, or an event message's
    own detail — each shown text bounded so a long history still renders."""
    payload = json.loads(data)
    time_created = (payload.get("time") or {}).get("created")
    message = {
        "type": mtype,
        "timeCreated": _epoch_datetime(time_created) if time_created else None,
        "agent": payload.get("agent") or "",
        "description": payload.get("description") or "",
        "text": _bounded_text(payload.get("text") or payload.get("summary") or ""),
        "parts": _assistant_parts(payload) if mtype == "assistant" else [],
    }
    if mtype != "assistant" and not message["text"]:
        message["text"] = _event_detail(payload)
    return message


def _assistant_parts(payload):
    """Every part of one assistant message as plain data: the reasoning,
    the tool calls with their input and output, and the text replies, each
    part's text bounded so long tool output stays renderable."""
    parts = []
    for part in payload.get("content") or []:
        kind = part.get("type") or "part"
        if kind == "text":
            parts.append({"kind": kind, "label": "", "text": _bounded_text(part.get("text") or "")})
        elif kind == "tool":
            parts.append(
                {"kind": kind, "label": _tool_label(part), "text": _bounded_text(_tool_text(part))}
            )
        else:
            part_text = part.get("text")
            if not isinstance(part_text, str):
                part_text = json.dumps(part)
            parts.append({"kind": kind, "label": kind, "text": _bounded_text(part_text)})
    return parts


def _tool_label(part):
    state = part.get("state") or {}
    return f"{part.get('name') or 'tool'} — {state.get('status') or ''}"


def _tool_text(part):
    """One tool call's own text: the input it was invoked with and the
    output it produced, so the history shows what the tool actually did."""
    state = part.get("state") or {}
    lines = []
    tool_input = json.dumps(state.get("input")) if state.get("input") is not None else ""
    if tool_input and tool_input != "{}":
        lines.append(tool_input)
    for output_piece in state.get("content") or []:
        if isinstance(output_piece, dict) and output_piece.get("text"):
            lines.append(output_piece["text"])
    return "\n".join(lines)


def _event_detail(payload):
    """The compact detail of an event message — idle, a model or agent
    switch, OpenCode's other non-conversational types — the message's own
    fields except its timestamps, so every message type in a history
    renders something readable."""
    detail = {key: value for key, value in payload.items() if key != "time"}
    return _bounded_text(json.dumps(detail))


def _bounded_text(text, limit=MESSAGE_TEXT_CHARS):
    """The text bounded to its first limit characters, the cut marked so
    a longer text is evident."""
    if len(text) > limit:
        return text[:limit] + "…"
    return text
