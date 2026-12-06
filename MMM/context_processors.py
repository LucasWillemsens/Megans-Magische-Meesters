"""Request context shared by every Jinja2 render: what the request's
authenticated account is allowed to see in the band-site navigation, the
on-page user-report controls every Magical Masters page carries, and the
corner user menu's idea dialog the demo pages carry."""

from django.urls import reverse

from . import account_access, dashboard_data
from .models import SiteSetting


def band_navigation(request):
    return {
        "isAdminAccount": account_access.is_admin_account(getattr(request, "user", None)),
    }


def user_report_controls(request):
    return {
        "userReportsEnabled": SiteSetting.user_reports_enabled(),
        "reportUrl": reverse("MMM:submitUserReport"),
    }


def user_idea_controls(request):
    return {
        "captureUserIdeaUrl": reverse("MMM:captureUserIdea"),
        "saveUserIdeaUrl": reverse("MMM:saveUserIdea"),
        "userIdeas": _page_ideas(request),
    }


def _page_ideas(request):
    user = getattr(request, "user", None)
    if not getattr(user, "is_authenticated", False):
        return []
    return dashboard_data.user_idea_entries(
        request.path, account_access.account_display_name(user)
    )
