"""The orchestration dashboard: one page per view, opened from the
overview and served only where the deployment enables it and only to
the designated admin account. The overview opens the dashboard on
three mode summaries as its whole content, a click anywhere on a
summary opening its mode's page — planning the goals in progress in
the priority order the roadmap gives them, each followed by its top
subgoals in the priority order its own description gives them, each
name painted with its priority color and each opening the mindmap on
its own goal; operational the day-fresh sessions — the running ones
marked live — each opening its read-only history, beside the line
the agents' steering currently
carries, shown only while steering exists; improving the rule
candidates as open points of criticism beside the newest entry of
every recently written memory ladder file, so the user sees at a
glance what the agents ran into — a block whose source holds nothing
renders nothing. Every mode page carries the way back to the
overview, and the sub pages the way back to the mode page that links
them: the planning page links the top priorities, the improving page
the rules and the agents.

The planning page is the mindmap: the roadmap one level at a time,
its drag reordering the subgoal lines of a level-1 goal description
or of the roadmap's own area listing — with touch input as with the
mouse: the touch drag lifts once the finger moves and holds the
page's scrolling still while it lasts, and a plain tap still
selects the goal — its form creating a new goal beneath the roadmap
root or the goal the map is drilled into, its checkboxes deleting
the selected roadmap goals from the plan at one
click, and its sidebar showing the selected goal's description as
the editable field it always is, saving through the same file save
every displayed file uses. The operational page combines the
steering edit at its top — the dashboard's write to the root
STEERING.md — with the running sessions the machine's OpenCode
server reports live: which sessions run right now and what each
works on — title, agent, model, tokens consumed — each opening the
same read-only history the session listing opens, a running session
of another repository rendering nowhere. The parked-questions queue
follows them: every 'Parked question:' line of the roadmap goals'
scratchpads and the roadmap's own ideas.md — the marker the devops
agent leaves when a prompt is too vague to interpret, a decided one
rewritten 'Resolved question:' — each row opening the mindmap on the
goal that holds it and, when a day-fresh session's last message
states the question, carrying the reply link that opens the prompt
form with that session chosen, the queue quiet while nothing parks a
question. The prompt form follows the queue: one prompt the user
types, delivered to a new session the server starts in the working
repository — under the title the form carries and the agent its
picker names, the repository's agent definitions, when they name
either — or to any day-fresh session the form names, a running one
or an idle one the server resumes with the prompt, its send never
waiting on the agent and its confirmation naming the session it
reached. The
session listing follows beneath it: the repository's
day-fresh sessions, newest first and concise — title, clock times,
summary, and the read-only history each row opens — with the
control beneath it widening the listing to every recorded session,
and every goal's detail view linking the sessions of the last week
whose titles name that goal; the session history view beside them is
a read, because session data is this machine's local storage, never
a repository artefact. The token usage follows the listing: the
day's, the calendar week's, and the calendar month's tokens and
cost, each the statistics the server totals for that range of the
dashboard's local time, beside the signed-in workspace's usage
limits — the Go meters' fills with their resets and the budgets'
spends — and every one of these live blocks shows the server's
unreachable state when no server answers, never breaking the page.
The improving page leads with the idea capture: one text the
user types and saves appends as a new idea to the roadmap's own
ideas.md — created by the first capture, the text stored verbatim —
with every captured idea listed beneath the form for later review,
newest last, and a text of nothing but whitespace answered with the
validation message rather than stored. The memory view follows: the
delivered root goals of done/, each carrying the description of its
delivered work as the editable field it always is and the read-only
histories of the sessions its own 'Sessions:' line names, its
delivered subgoals nested collapsed inside it, each opening to its
own description, the memory ladder files of the work beneath it
placing themselves under the goal they belong to, and the rule
candidates of every candidates.md that holds them, reorderable by
mouse or touch drag. The
improving page also links the rules
page — the rules and their current-planning priority marks — and
the agents page — the agent definitions beside the context files
agents read. The
dashboard's remaining writes reorder the candidates in a
candidates.md file, write and clear the current-planning priority
marks of rules and candidates, capture an idea into the roadmap's
own ideas.md, and save the edited content of any displayed file.

The mindmap's own detail view — the selected goal's description
with breadcrumbs — renders client-side from the goal details the page
ships as one JSON script payload, so selecting a goal opens instantly
without a reload; the view's breadcrumb segments navigate the map's
traversal, every goal segment drilling the view into that goal — it
becomes the current node with its children shown beneath it, the
selected goal's own segment included, a goal without subgoals visibly
blocked with its reason — while every save still round-trips through
the server views below.

The agent-loop write sits beside the save views, reusing
_dashboard_gate: sendPrompt posts one prompt to the OpenCode server
— a new session the server starts in the working repository, under
the posted agent and title when the form carried them, or the
day-fresh session the posted id names, which the server resumes
when it ended its turn idle — and lands back on the operational
page, the confirmation note naming the session the prompt reached,
an unreachable or rejecting server landing the
error state instead, so the prompt's fate is always visible. All
shown data comes from dashboard_data — the repository artefacts and
the machine's recorded sessions — and from the live OpenCode
server's API through opencode_server, whose unreachable state never
breaks the page.
"""

import json
import urllib.error
from urllib.parse import quote

from django.conf import settings
from django.contrib.auth.views import redirect_to_login
from django.http import HttpResponseBadRequest, HttpResponseForbidden, HttpResponseNotFound
from django.shortcuts import redirect, render
from django.urls import reverse

from . import dashboard_data, opencode_server
from .account_access import is_admin_account

OVERVIEW_SESSIONS = 4


def dashboard(request):
    blocked = _dashboard_gate(request)
    if blocked:
        return blocked
    displayed = dashboard_data.displayed_files()
    candidate_files = dashboard_data.candidate_files()
    mindmap = dashboard_data.mindmap()
    planning_priorities = dashboard_data.planning_priorities()
    show_all_sessions = request.GET.get("sessions", "") == "all"
    sessions = dashboard_data.opencode_sessions(
        max_age_hours=None if show_all_sessions else dashboard_data.SESSION_LISTING_HOURS
    )
    for session in sessions:
        session["url"] = reverse("MMM:sessionHistory", args=[session["id"]])
    server_report = opencode_server.server_report()
    running_sessions = server_report["runningSessions"]
    running_session_ids = {session["id"] for session in running_sessions or []}
    for session in sessions:
        session["running"] = session["id"] in running_session_ids
    for session in running_sessions or []:
        session["url"] = reverse("MMM:sessionHistory", args=[session["id"]])
    goal_details = dashboard_data.details_with_recent_sessions(mindmap["details"])
    for detail in goal_details.values():
        for session in detail["sessions"]:
            session["url"] = reverse("MMM:sessionHistory", args=[session["id"]])
    parked_questions = dashboard_data.parked_questions()
    for question in parked_questions:
        question["replyUrl"] = (
            reverse("MMM:dashboard") + "?reply=" + quote(question["sessionId"]) + "#sessions"
            if question["sessionId"]
            else ""
        )
    done_items = dashboard_data.done_items()
    for item in done_items:
        for session in item["sessions"]:
            session["url"] = reverse("MMM:sessionHistory", args=[session["id"]])
    rules = dashboard_data.rules_files()
    steering_content = dashboard_data.steering_content()
    overview_candidates = [
        {"title": candidate["title"], "path": file["path"]}
        for file in candidate_files
        for candidate in file["candidates"]
    ]
    saved_path = request.GET.get("saved", "")
    prompted_session_id = request.GET.get("prompted", "")
    prompted_session_name = next(
        (
            session["title"]
            for session in (running_sessions or []) + sessions
            if session["id"] == prompted_session_id
        ),
        prompted_session_id,
    )
    prompt_error = request.GET.get("promptError", "")
    if prompt_error not in ("unreachable", "rejected"):
        prompt_error = ""
    context = {
        "mindmap": mindmap,
        "mindmapDetailsJson": _json_script_payload(goal_details),
        "memoryFiles": dashboard_data.unplaced_memory_files(),
        "doneItems": done_items,
        "candidateFiles": candidate_files,
        "ideas": dashboard_data.ideas(),
        "overviewCandidates": overview_candidates,
        "wipGoals": dashboard_data.wip_goals(mindmap),
        "planningPriorities": planning_priorities,
        "recentMemoryEntries": dashboard_data.recent_memory_entries(),
        "rules": rules,
        "contextFiles": dashboard_data.context_files(),
        "agents": dashboard_data.agent_definitions(),
        "sessions": sessions,
        "overviewSessions": sessions[:OVERVIEW_SESSIONS],
        "runningSessions": running_sessions,
        "parkedQuestions": parked_questions,
        "replySessionId": request.GET.get("reply", ""),
        "tokenUsage": server_report["tokenUsage"],
        "usageLimits": server_report["usageLimits"],
        "sessionsShowAll": show_all_sessions,
        "olderSessionsExist": (
            not show_all_sessions and dashboard_data.has_older_sessions()
        ),
        "allSessionsUrl": reverse("MMM:dashboard") + "?sessions=all#sessions",
        "recentSessionsUrl": reverse("MMM:dashboard") + "#sessions",
        "steeringPreview": next(
            (line.strip() for line in steering_content.splitlines() if line.strip()),
            "",
        ),
        "steeringContent": steering_content,
        "steeringExists": dashboard_data.steering_path().exists(),
        "savedFile": saved_path if saved_path in displayed else "",
        "promptedSessionName": prompted_session_name,
        "promptError": prompt_error,
        "saveSteeringUrl": reverse("MMM:saveSteering"),
        "captureIdeaUrl": reverse("MMM:captureIdea"),
        "saveCandidateOrderUrl": reverse("MMM:saveCandidateOrder"),
        "togglePlanningPriorityUrl": reverse("MMM:togglePlanningPriority"),
        "saveGoalOrderUrl": reverse("MMM:saveGoalOrder"),
        "deleteGoalsUrl": reverse("MMM:deleteGoals"),
        "createGoalUrl": reverse("MMM:createGoal"),
        "saveFileUrl": reverse("MMM:saveFile"),
        "sendPromptUrl": reverse("MMM:sendPrompt"),
    }
    return render(request, "MMM/dashboard.jinja2", context)


def saveSteering(request):
    blocked = _dashboard_gate(request)
    if blocked:
        return blocked
    if request.method != "POST":
        return redirect(reverse("MMM:dashboard"))
    dashboard_data.save_steering(request.POST.get("steering", ""))
    return redirect(reverse("MMM:dashboard") + "#sessions")


def captureIdea(request):
    """Appends the posted idea text to the roadmap's own ideas.md — the
    improving page's idea capture, beside the steering write — after the
    shared gate; a text of nothing but whitespace is answered with the
    validation message rather than stored. The redirect lands back on
    the improving page, where the captured-ideas list shows the new
    idea at its end."""
    blocked = _dashboard_gate(request)
    if blocked:
        return blocked
    if request.method != "POST":
        return redirect(reverse("MMM:dashboard"))
    idea_text = request.POST.get("idea", "").strip()
    if not idea_text:
        return HttpResponseBadRequest("The idea is empty.")
    dashboard_data.capture_idea(idea_text)
    return redirect(reverse("MMM:dashboard") + "#memory")


def saveCandidateOrder(request):
    """Writes the posted candidate order into the candidates.md file it
    names — the dashboard's second write — after the shared gate; a path
    or order that does not match a displayed candidates.md file is
    answered with the validation message rather than written."""
    blocked = _dashboard_gate(request)
    if blocked:
        return blocked
    if request.method != "POST":
        return redirect(reverse("MMM:dashboard"))
    try:
        dashboard_data.save_candidate_order(
            request.POST.get("path", ""),
            request.POST.get("order", ""),
        )
    except ValueError as error:
        return HttpResponseBadRequest(str(error))
    return redirect(reverse("MMM:dashboard") + "#memory")


def togglePlanningPriority(request):
    """Writes or clears the current-planning priority mark the posted
    checkbox carries — the write behind every rule and candidate row's
    checkbox — after the shared gate: a path that is not an existing
    rule file in rules/, or a candidates.md that does not hold exactly
    one candidate of the posted name, is answered with the validation
    message rather than written. The redirect lands back on the section
    the marked row lives in."""
    blocked = _dashboard_gate(request)
    if blocked:
        return blocked
    if request.method != "POST":
        return redirect(reverse("MMM:dashboard"))
    path = request.POST.get("path", "")
    candidate_title = request.POST.get("candidate", "")
    marked = request.POST.get("mark", "") == "true"
    try:
        if candidate_title:
            dashboard_data.set_candidate_planning_priority(path, candidate_title, marked)
        else:
            dashboard_data.set_rule_planning_priority(path, marked)
    except ValueError as error:
        return HttpResponseBadRequest(str(error))
    section = request.POST.get("from", "")
    if section not in ("rules", "memory", "priorities"):
        section = "memory" if candidate_title else "rules"
    return redirect(reverse("MMM:dashboard") + "#" + section)


def saveGoalOrder(request):
    """Writes the posted goal order into the level-1 description.txt or
    the roadmap's own area listing it names — the mindmap's drag-and-drop
    save, beside the candidate-order write — after the shared gate; a
    path or order that does not match a displayed level-1 description's
    or the area listing's subgoal entries is answered with the validation
    message rather than written. The redirect lands back on the mindmap
    at the level and drill focus the posted view state carries, which
    renders the saved order as the node colors."""
    blocked = _dashboard_gate(request)
    if blocked:
        return blocked
    if request.method != "POST":
        return redirect(reverse("MMM:dashboard"))
    try:
        dashboard_data.save_goal_order(
            request.POST.get("path", ""),
            request.POST.get("order", ""),
        )
    except ValueError as error:
        return HttpResponseBadRequest(str(error))
    return redirect(_mindmap_return_url(request))


def createGoal(request):
    """Creates the posted goal beneath the posted parent — the mindmap's
    new-goal write — after the shared gate: a new goal directory with its
    own empty description.txt, listed by an appended subgoal line in the
    parent's own description, creating that listing when the parent is
    the roadmap root or a goal without a description. A parent that is
    not the roadmap root or an existing goal beneath it, or a name that
    is not one safe unused directory segment, is answered with the
    validation message rather than created. The redirect lands back on
    the mindmap carrying the new goal's description as the saved one, so
    the sidebar opens the new goal at once."""
    blocked = _dashboard_gate(request)
    if blocked:
        return blocked
    if request.method != "POST":
        return redirect(reverse("MMM:dashboard"))
    try:
        description_path = dashboard_data.create_goal(
            request.POST.get("parent", ""),
            request.POST.get("name", ""),
        )
    except ValueError as error:
        return HttpResponseBadRequest(str(error))
    return redirect(f"{reverse('MMM:dashboard')}?saved={quote(description_path)}#mindmap")


def deleteGoals(request):
    """Removes the roadmap goal directories the mindmap's selection
    posted — the delete action behind the map's checkboxes, at one click
    — after the shared gate; a selection that names no goal or a path
    that is not an existing roadmap goal directory is answered with the
    validation message rather than deleted, and the redirect lands back
    on the mindmap without the deleted goals, at the level the deletion
    happened in."""
    blocked = _dashboard_gate(request)
    if blocked:
        return blocked
    if request.method != "POST":
        return redirect(reverse("MMM:dashboard"))
    try:
        dashboard_data.delete_goals(request.POST.get("paths", ""))
    except ValueError as error:
        return HttpResponseBadRequest(str(error))
    return redirect(_mindmap_return_url(request))


def _mindmap_return_url(request):
    """The dashboard URL the mindmap's writes land on: the level and
    drill focus the posted view state carries come back as parameters,
    so the reloaded map reopens the slice the user was looking at; a
    level or focus the rendered tree does not hold falls back to the
    whole top level."""
    tree = dashboard_data.mindmap()
    level = request.POST.get("level", "")
    if level not in {str(number) for number in tree["levels"]}:
        level = "1"
    focus = request.POST.get("focus", "")
    if focus not in tree["details"]:
        focus = ""
    return f"{reverse('MMM:dashboard')}?level={level}&focus={quote(focus)}#mindmap"


def saveFile(request):
    """Writes the posted content into the displayed file the posted path
    names — the dashboard's general file save, beside the steering and
    candidate-order writes — after the shared gate; a path that does not
    name an existing displayed file is answered with the validation
    message rather than written. The redirect lands back on the section
    that shows the file, carrying the saved path for the confirmation."""
    blocked = _dashboard_gate(request)
    if blocked:
        return blocked
    if request.method != "POST":
        return redirect(reverse("MMM:dashboard"))
    path = request.POST.get("path", "")
    try:
        section = dashboard_data.save_file(path, request.POST.get("content", ""))
    except ValueError as error:
        return HttpResponseBadRequest(str(error))
    return redirect(f"{reverse('MMM:dashboard')}?saved={quote(path)}#{section}")


def sendPrompt(request):
    """Delivers the prompt the dashboard's user typed to an OpenCode
    agent session — the operational page's agent-loop write — after the
    shared gate: the day-fresh session the posted id names, a running
    one or an idle one the server resumes with the prompt, or a new
    session the server creates in the working repository when no
    session was posted, running the posted agent under the posted
    title, both of which the create leaves out when the form carries
    neither. An empty prompt is answered with the validation message
    rather than sent. The send returns as soon as the server has taken
    the prompt — the agent works after the request already finished —
    and the redirect lands back on the operational page carrying the
    sent session for the confirmation note; a server that does not
    answer, or answers with an error, lands back carrying the error
    state instead, so the prompt's fate is always visible."""
    blocked = _dashboard_gate(request)
    if blocked:
        return blocked
    if request.method != "POST":
        return redirect(reverse("MMM:dashboard"))
    prompt_text = request.POST.get("prompt", "").strip()
    if not prompt_text:
        return HttpResponseBadRequest("The prompt is empty.")
    try:
        sent_session_id = opencode_server.send_prompt(
            prompt_text,
            request.POST.get("session", ""),
            request.POST.get("agent", "").strip(),
            request.POST.get("title", "").strip(),
        )
    except urllib.error.HTTPError:
        return redirect(reverse("MMM:dashboard") + "?promptError=rejected#sessions")
    except (OSError, ValueError, KeyError, TypeError):
        return redirect(reverse("MMM:dashboard") + "?promptError=unreachable#sessions")
    return redirect(f"{reverse('MMM:dashboard')}?prompted={quote(sent_session_id)}#sessions")


def sessionHistory(request, session_id):
    """The complete message history of one listed OpenCode session — the
    dashboard's session selection — after the shared gate; an id that
    names no session of the working repository, including another
    repository's, is answered as not found rather than a history. The
    messages reach the template as sessionMessages because the framework's
    flash-messages context processor already owns the context key
    'messages'."""
    blocked = _dashboard_gate(request)
    if blocked:
        return blocked
    history = dashboard_data.session_history(session_id)
    if history is None:
        return HttpResponseNotFound(
            "No OpenCode session with this id was found for the working repository."
        )
    return render(
        request,
        "MMM/dashboard_session.jinja2",
        {"session": history["session"], "sessionMessages": history["messages"]},
    )


def _dashboard_gate(request):
    """A deployment without the flag serves nothing of the dashboard, an
    anonymous visitor is sent to the login first, and every account but the
    designated admin is denied."""
    if not settings.DASHBOARD_ENABLED:
        return HttpResponseNotFound("The dashboard is not enabled on this deployment.")
    if not request.user.is_authenticated:
        return redirect_to_login(reverse("MMM:dashboard"))
    if not is_admin_account(request.user):
        return HttpResponseForbidden(
            "The dashboard is accessible only to the designated admin account."
        )
    return None


def _json_script_payload(data):
    """The goal details serialized for the mindmap section's JSON script
    tag: <, >, and & escaped to their JSON unicode forms, so no file
    content can close the script tag, and the template can mark the
    payload safe without opening an escape."""
    return (
        json.dumps(data)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )
