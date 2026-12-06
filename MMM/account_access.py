from django.conf import settings

from allauth.account.models import EmailAddress

from .models import Player


def linked_player(user):
    if not getattr(user, "is_authenticated", False):
        return None
    return Player.objects.filter(account=user).first()


def account_display_name(user):
    if not getattr(user, "is_authenticated", False):
        return ""
    linked = linked_player(user)
    return linked.name if linked is not None else user.get_username()


def is_admin_account(user):
    if not getattr(user, "is_authenticated", False):
        return False
    return (
        EmailAddress.objects
        .filter(user=user, verified=True, email__iexact=settings.ADMIN_EMAIL)
        .exists()
    )
