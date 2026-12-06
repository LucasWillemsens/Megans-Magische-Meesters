import re
import urllib.error

from django.contrib.auth.views import redirect_to_login
from django.http import (
    HttpResponseBadRequest,
    HttpResponseForbidden,
    HttpResponseNotFound,
)
from django.shortcuts import redirect
from django.urls import reverse

from . import dashboard_data, opencode_server
from .account_access import account_display_name, is_admin_account
from .models import Game, SiteSetting

GAME_IN_PATH = re.compile(r"/game/(\d+)/")
PAGE_PATH = re.compile(r"^/[\w\-./#]*$")
PROMPT_TITLE_CHARS = 60


def submitUserReport(request):
    if not SiteSetting.user_reports_enabled():
        return HttpResponseNotFound(
            "On-page user reports are not enabled on this deployment."
        )
    if request.method != "POST":
        return redirect(reverse("MMM:home"))
    if not request.user.is_authenticated:
        return redirect_to_login(reverse("MMM:submitUserReport"))
    note = request.POST.get("note", "").strip()
    page_path = request.POST.get("page", "")
    if not note:
        return HttpResponseBadRequest("The report note is empty.")
    if PAGE_PATH.match(page_path) is None or "//" in page_path:
        return HttpResponseBadRequest("The reported page is not a path of this site.")
    game_id = page_game_id(page_path)
    dashboard_data.capture_user_report(
        note, page_path, game_id, account_display_name(request.user)
    )
    try:
        opencode_server.send_prompt(
            _report_prompt(note, page_path, game_id),
            title=_report_title(note),
        )
    except (urllib.error.HTTPError, OSError, ValueError, KeyError, TypeError):
        return redirect(f"{page_path}?userReport=agent-unreached")
    return redirect(f"{page_path}?userReport=recorded")


def toggleUserReports(request):
    if request.method != "POST":
        return redirect(reverse("MMM:demoSettings"))
    if not is_admin_account(request.user):
        return HttpResponseForbidden(
            "The user-reports switch is changeable only by the designated admin account."
        )
    enabled = request.POST.get("enable", "") == "true"
    setting = SiteSetting.objects.first()
    if setting is None:
        SiteSetting.objects.create(userReportsEnabled=enabled)
    else:
        setting.userReportsEnabled = enabled
        setting.save(update_fields=["userReportsEnabled"])
    return redirect(reverse("MMM:demoSettings"))


def page_game_id(page_path):
    """The id of the game a page path shows, when it shows one that
    exists."""
    match = GAME_IN_PATH.search(page_path)
    if match is None:
        return None
    game_id = int(match.group(1))
    return game_id if Game.objects.filter(pk=game_id).exists() else None


def _report_title(note):
    first_line = note.partition("\n")[0]
    return f"User report: {first_line[:PROMPT_TITLE_CHARS]}"


def _report_prompt(note, page_path, game_id):
    game_line = f", the game state of game {game_id}" if game_id is not None else ""
    return (
        "A player reported a note on a Magical Masters page and it is recorded"
        " as the newest '## User report:' entry of roadmap/ideas.md — read it"
        " there for the exact note and its context. Pick the report up: when"
        " the working repository is on a test branch, create the pull-request"
        " comment that carries the note to that branch's review; otherwise"
        " weigh it as a potential goal in the roadmap area it belongs to.\n"
        f"Reported page: {page_path}{game_line}.\n\n"
        f"The reported note:\n{note}"
    )
