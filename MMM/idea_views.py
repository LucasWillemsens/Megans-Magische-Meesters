from django.contrib.auth.views import redirect_to_login
from django.http import HttpResponseBadRequest, HttpResponseForbidden
from django.shortcuts import redirect
from django.urls import reverse

from . import dashboard_data
from .account_access import account_display_name, is_admin_account
from .report_views import PAGE_PATH, page_game_id


def captureUserIdea(request):
    if request.method != "POST":
        return redirect(reverse("MMM:home"))
    if not request.user.is_authenticated:
        return redirect_to_login(reverse("MMM:captureUserIdea"))
    idea_text = request.POST.get("idea", "").strip()
    page_path = request.POST.get("page", "")
    if not idea_text:
        return HttpResponseBadRequest("The idea is empty.")
    if PAGE_PATH.match(page_path) is None or "//" in page_path:
        return HttpResponseBadRequest("The idea's page is not a path of this site.")
    dashboard_data.capture_user_idea(
        idea_text,
        page_path,
        page_game_id(page_path),
        account_display_name(request.user),
        request.POST.get("html", ""),
    )
    return redirect(_recorded_url(page_path))


def saveUserIdea(request):
    if request.method != "POST":
        return redirect(reverse("MMM:home"))
    if not request.user.is_authenticated:
        return redirect_to_login(reverse("MMM:saveUserIdea"))
    title = request.POST.get("idea", "")
    new_title = request.POST.get("title", "").strip()
    page_path = request.POST.get("page", "")
    if PAGE_PATH.match(page_path) is None or "//" in page_path:
        return HttpResponseBadRequest("The idea's page is not a path of this site.")
    if not new_title:
        return HttpResponseBadRequest("The idea's heading is empty.")
    if len(new_title.splitlines()) > 1:
        return HttpResponseBadRequest("The idea's heading must be one line.")
    author_name = None if is_admin_account(request.user) else account_display_name(request.user)
    try:
        entry = dashboard_data.idea_entry(title, author_name)
        if author_name is not None and entry["author"] != author_name:
            return HttpResponseForbidden(
                "Only the player who wrote this idea and the admin account can edit it."
            )
        dashboard_data.save_idea_text(
            title, author_name, new_title, request.POST.get("prose", "")
        )
    except ValueError as error:
        return HttpResponseBadRequest(str(error))
    return redirect(_recorded_url(page_path))


def _recorded_url(page_path):
    path, _, fragment = page_path.partition("#")
    return f"{path}?idea=recorded" + (f"#{fragment}" if fragment else "")
