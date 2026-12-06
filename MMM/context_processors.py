"""Request context shared by every Jinja2 render: what the request's
authenticated account is allowed to see in the band-site navigation, and
the on-page user-report controls every Magical Masters page carries."""

from django.urls import reverse

from . import account_access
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
