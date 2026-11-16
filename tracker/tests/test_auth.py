"""Signing in.

Email stays the canonical identifier; the username is a convenience alias on
top. These pin both paths, and the two cases where being lax would be a
security problem rather than a convenience.
"""

import pytest
from django.contrib.auth import authenticate
from django.urls import reverse

from tracker.models import Household, User

pytestmark = pytest.mark.django_db

PASSWORD = "correct-horse-battery"


@pytest.fixture
def account(db):
    household = Household.objects.create(name="Test House")
    return User.objects.create_user(
        email="choon@example.com",
        password=PASSWORD,
        username="choon",
        payer_name="Choon",
        household=household,
    )


def test_sign_in_with_the_username(account):
    assert authenticate(username="choon", password=PASSWORD) == account


def test_sign_in_with_the_email(account):
    assert authenticate(username="choon@example.com", password=PASSWORD) == account


def test_either_identifier_is_case_insensitive(account):
    assert authenticate(username="CHOON", password=PASSWORD) == account
    assert authenticate(username="Choon@Example.com", password=PASSWORD) == account


def test_surrounding_whitespace_is_forgiven(account):
    # Phone keyboards add a trailing space often enough to be worth handling.
    assert authenticate(username="  choon  ", password=PASSWORD) == account


def test_a_wrong_password_fails(account):
    assert authenticate(username="choon", password="wrong-password-entirely") is None


def test_an_unknown_identifier_fails(db):
    assert authenticate(username="nobody", password=PASSWORD) is None


def test_an_inactive_account_cannot_sign_in(account):
    account.is_active = False
    account.save()
    assert authenticate(username="choon", password=PASSWORD) is None


def test_an_ambiguous_identifier_is_refused(db):
    """One person's username matching another's email opens neither.

    Guessing which was meant is how the wrong account gets opened, so this
    fails closed rather than picking one.
    """
    User.objects.create_user(email="shared@example.com", password=PASSWORD, username="alpha")
    User.objects.create_user(email="beta@example.com", password=PASSWORD, username="shared@example.com")
    assert authenticate(username="shared@example.com", password=PASSWORD) is None


def test_several_accounts_may_have_no_username(db):
    """Unset is NULL, not "", so the unique index does not collide."""
    User.objects.create_user(email="a@example.com", password=PASSWORD)
    User.objects.create_user(email="b@example.com", password=PASSWORD)
    assert User.objects.filter(username__isnull=True).count() == 2


def test_the_login_page_accepts_a_username(client, account):
    response = client.post(
        reverse("login"), {"username": "choon", "password": PASSWORD}, follow=True
    )
    assert response.status_code == 200
    assert response.context["user"].is_authenticated


def test_the_login_page_does_not_reject_a_non_email_before_checking(client, account):
    """The field is a CharField on purpose.

    As an EmailField it would refuse "choon" on shape alone, before the backend
    ever looked it up.
    """
    response = client.post(reverse("login"), {"username": "choon", "password": "wrong"})
    assert response.status_code == 200
    assert b"valid email" not in response.content.lower()
