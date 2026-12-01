"""URL map.

Flat on purpose: this is one app with a dozen pages, and a nested include per
section would be routing ceremony with nothing to route.
"""

from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import path

from tracker import views
from tracker.forms import EmailLoginForm

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("add/", views.quick_add, name="quick_add"),
    path("items/", views.item_list, name="item_list"),
    path("items/new/", views.item_create, name="item_create"),
    path("items/<int:pk>/", views.item_detail, name="item_detail"),
    path("items/<int:pk>/edit/", views.item_edit, name="item_edit"),
    path("items/<int:pk>/delete/", views.item_delete, name="item_delete"),
    path("payments/<int:pk>/settle/", views.payment_settle, name="payment_settle"),
    path("payments/<int:pk>/unsettle/", views.payment_unsettle, name="payment_unsettle"),
    path("payments/<int:pk>/skip/", views.payment_skip, name="payment_skip"),
    path("payments/settle-auto/", views.settle_auto_pay, name="settle_auto_pay"),
    path("finance/", views.finance, name="finance"),
    path("settle/", views.settle, name="settle"),
    path("settle/<int:pk>/paid/", views.settle_mark, name="settle_mark"),
    path("settle/<int:pk>/undo/", views.settle_unmark, name="settle_unmark"),
    path("settle/all/", views.settle_all, name="settle_all"),
    path("calendar/", views.calendar_view, name="calendar"),
    path("settings/", views.settings_view, name="settings"),
    path(
        "login/",
        auth_views.LoginView.as_view(
            template_name="registration/login.html",
            authentication_form=EmailLoginForm,
            redirect_authenticated_user=True,
        ),
        name="login",
    ),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path(
        "password/",
        auth_views.PasswordChangeView.as_view(
            template_name="registration/password_change.html",
            success_url="/settings/",
        ),
        name="password_change",
    ),
    path("admin/", admin.site.urls),
]
