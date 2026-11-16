"""Signing in with either an email address or a short username."""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend
from django.db.models import Q


class EmailOrUsernameBackend(ModelBackend):
    """Resolves the typed identifier against email first, then username.

    Email remains the canonical identifier - it is what ``USERNAME_FIELD``
    points at - and this only widens what the login form will accept, because
    typing "choon" on a phone keyboard beats typing an address.
    """

    def authenticate(self, request, username=None, password=None, **kwargs):
        UserModel = get_user_model()

        if username is None:
            username = kwargs.get(UserModel.USERNAME_FIELD) or kwargs.get("email")
        if not username or not password:
            return None

        try:
            user = UserModel.objects.get(
                Q(email__iexact=username.strip()) | Q(username__iexact=username.strip())
            )
        except UserModel.DoesNotExist:
            # Hash anyway, so a missing account takes as long as a wrong
            # password. Without this the response time tells an attacker which
            # addresses exist. Django's own ModelBackend does the same.
            UserModel().set_password(password)
            return None
        except UserModel.MultipleObjectsReturned:
            # One person's username matching another's email is ambiguous, and
            # guessing which was meant is how the wrong account gets opened.
            return None

        if user.check_password(password) and self.user_can_authenticate(user):
            return user
        return None
