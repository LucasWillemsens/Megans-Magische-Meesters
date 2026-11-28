"""The orchestration dashboard: one page aggregating the repo's planning
artefacts and the OpenCode sessions recorded on this machine, served only
where the deployment enables it and only to the designated admin account.
Editing the root STEERING.md is the dashboard's one write.

The planned agent-loops controls (starting sessions, sending prompts to
running agents) belong beside saveSteering here, reusing _dashboard_gate,
once the loop integration exists. All shown data comes from
dashboard_data, the single seam a future OpenCode server API can plug into.
"""

from django.conf import settings
from django.contrib.auth.views import redirect_to_login
from django.http import HttpResponseForbidden, HttpResponseNotFound
from django.shortcuts import redirect, render
from django.urls import reverse

from . import dashboard_data
from .account_access import is_admin_account


def dashboard(request):
    blocked = _dashboard_gate(request)
    if blocked:
        return blocked
    context = {
        "roadmapGoals": dashboard_data.roadmap_goals(),
        "doneItems": dashboard_data.done_items(),
        "rules": dashboard_data.rules_files(),
        "contextFiles": dashboard_data.context_files(),
        "agents": dashboard_data.agent_definitions(),
        "sessions": dashboard_data.opencode_sessions(),
        "steeringContent": dashboard_data.steering_content(),
        "steeringExists": dashboard_data.steering_path().exists(),
        "saveSteeringUrl": reverse("MMM:saveSteering"),
    }
    return render(request, "MMM/dashboard.jinja2", context)


def saveSteering(request):
    blocked = _dashboard_gate(request)
    if blocked:
        return blocked
    if request.method != "POST":
        return redirect(reverse("MMM:dashboard"))
    dashboard_data.save_steering(request.POST.get("steering", ""))
    return redirect(reverse("MMM:dashboard") + "#steering")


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
