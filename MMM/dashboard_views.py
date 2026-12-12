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
    failure_signals = dashboard_data.failure_signals()
    merged_pull_request = request.GET.get("merged", "")
    if not merged_pull_request.isdigit():
        merged_pull_request = ""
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
        "openChanges": dashboard_data.open_changes(),
        "pullRequests": dashboard_data.open_pull_requests(),
        "mergedPullRequest": merged_pull_request,
        "deployedProduction": request.GET.get("deployed", "") == "true",
        "parkedQuestions": parked_questions,
        "failureSignals": failure_signals,
        "failureSignalsClean": not any(
            group["entries"] or group["unavailable"] for group in failure_signals
        ),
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
        "saveIdeaUrl": reverse("MMM:saveUserIdea"),
        "saveCandidateTextUrl": reverse("MMM:saveCandidateText"),
        "acceptCandidateUrl": reverse("MMM:acceptCandidate"),
        "denyCandidateUrl": reverse("MMM:denyCandidate"),
        "togglePlanningPriorityUrl": reverse("MMM:togglePlanningPriority"),
        "saveGoalOrderUrl": reverse("MMM:saveGoalOrder"),
        "deleteGoalsUrl": reverse("MMM:deleteGoals"),
        "createGoalUrl": reverse("MMM:createGoal"),
        "saveFileUrl": reverse("MMM:saveFile"),
        "sendPromptUrl": reverse("MMM:sendPrompt"),
        "askCriticUrl": reverse("MMM:askCritic"),
        "memoryCriticPaths": ",".join(
            entry["path"] for entry in dashboard_data.memory_files()
        ),
        "mergePullRequestUrl": reverse("MMM:mergePullRequest"),
        "deployProductionUrl": reverse("MMM:deployProduction"),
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


def saveCandidateText(request):
    blocked = _dashboard_gate(request)
    if blocked:
        return blocked
    if request.method != "POST":
        return redirect(reverse("MMM:dashboard"))
    try:
        dashboard_data.save_candidate_text(
            request.POST.get("path", ""),
            request.POST.get("candidate", ""),
            request.POST.get("text", ""),
        )
    except ValueError as error:
        return HttpResponseBadRequest(str(error))
    return redirect(reverse("MMM:dashboard") + "#memory")


def acceptCandidate(request):
    blocked = _dashboard_gate(request)
    if blocked:
        return blocked
    if request.method != "POST":
        return redirect(reverse("MMM:dashboard"))
    try:
        rule_path = dashboard_data.accept_candidate(
            request.POST.get("path", ""),
            request.POST.get("candidate", ""),
        )
    except ValueError as error:
        return HttpResponseBadRequest(str(error))
    return redirect(f"{reverse('MMM:dashboard')}?saved={quote(rule_path)}#rules")


def denyCandidate(request):
    blocked = _dashboard_gate(request)
    if blocked:
        return blocked
    if request.method != "POST":
        return redirect(reverse("MMM:dashboard"))
    try:
        dashboard_data.deny_candidate(
            request.POST.get("path", ""),
            request.POST.get("candidate", ""),
        )
    except ValueError as error:
        return HttpResponseBadRequest(str(error))
    return redirect(reverse("MMM:dashboard") + "#memory")


def togglePlanningPriority(request):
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
    tree = dashboard_data.mindmap()
    level = request.POST.get("level", "")
    if level not in {str(number) for number in tree["levels"]}:
        level = "1"
    focus = request.POST.get("focus", "")
    if focus not in tree["details"]:
        focus = ""
    return f"{reverse('MMM:dashboard')}?level={level}&focus={quote(focus)}#mindmap"


def saveFile(request):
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
    blocked = _dashboard_gate(request)
    if blocked:
        return blocked
    if request.method != "POST":
        return redirect(reverse("MMM:dashboard"))
    prompt_text = request.POST.get("prompt", "").strip()
    if not prompt_text:
        return HttpResponseBadRequest("The prompt is empty.")
    return _deliver_prompt(
        prompt_text,
        request.POST.get("session", ""),
        request.POST.get("agent", "").strip(),
        request.POST.get("title", "").strip(),
    )


def askCritic(request):
    blocked = _dashboard_gate(request)
    if blocked:
        return blocked
    if request.method != "POST":
        return redirect(reverse("MMM:dashboard"))
    try:
        prompt_text = dashboard_data.memory_critic_prompt(request.POST.get("paths", ""))
    except ValueError as error:
        return HttpResponseBadRequest(str(error))
    return _deliver_prompt(prompt_text, "", "critic", "Memory ladder review")


def _deliver_prompt(prompt_text, session_id="", agent="", title=""):
    try:
        sent_session_id = opencode_server.send_prompt(prompt_text, session_id, agent, title)
    except urllib.error.HTTPError:
        return redirect(reverse("MMM:dashboard") + "?promptError=rejected#sessions")
    except (OSError, ValueError, KeyError, TypeError):
        return redirect(reverse("MMM:dashboard") + "?promptError=unreachable#sessions")
    return redirect(f"{reverse('MMM:dashboard')}?prompted={quote(sent_session_id)}#sessions")


def mergePullRequest(request):
    blocked = _dashboard_gate(request)
    if blocked:
        return blocked
    if request.method != "POST":
        return redirect(reverse("MMM:dashboard"))
    if request.POST.get("confirm") != "confirmed":
        return HttpResponseBadRequest(
            "Confirm the merge first — merging cannot be undone."
        )
    try:
        merged_number = dashboard_data.merge_pull_request(request.POST.get("number", ""))
    except ValueError as error:
        return HttpResponseBadRequest(str(error))
    return redirect(f"{reverse('MMM:dashboard')}?merged={merged_number}#sessions")


def deployProduction(request):
    blocked = _dashboard_gate(request)
    if blocked:
        return blocked
    if request.method != "POST":
        return redirect(reverse("MMM:dashboard"))
    if request.POST.get("confirm") != "confirmed":
        return HttpResponseBadRequest(
            "Confirm the redeploy first — it rebuilds production from main and swaps"
            " the running server."
        )
    try:
        dashboard_data.deploy_production()
    except ValueError as error:
        return HttpResponseBadRequest(str(error))
    return redirect(reverse("MMM:dashboard") + "?deployed=true#sessions")


def sessionHistory(request, session_id):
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
    return (
        json.dumps(data)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )
