"""Admin.

Worth wiring up properly rather than leaving at the defaults: on a host with no
shell worth speaking of, this is the repair tool when a row needs fixing by
hand, and the fastest way to check what the importer actually wrote.
"""

from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .models import Category, Household, Item, Payment, User


@admin.register(Household)
class HouseholdAdmin(admin.ModelAdmin):
    list_display = ("name", "created_at")


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    ordering = ("email",)
    list_display = ("email", "username", "payer_name", "household", "is_staff")
    list_filter = ("is_staff", "is_superuser", "household")
    search_fields = ("email", "username", "first_name", "last_name")
    fieldsets = (
        (None, {"fields": ("email", "username", "password")}),
        ("Personal", {"fields": ("first_name", "last_name")}),
        ("Tracker", {"fields": ("household", "payer_name", "currency", "timezone")}),
        (
            "Permissions",
            {"fields": ("is_active", "is_staff", "is_superuser", "groups", "user_permissions")},
        ),
        ("Dates", {"fields": ("last_login", "date_joined")}),
    )
    add_fieldsets = (
        (
            None,
            {
                "classes": ("wide",),
                "fields": ("email", "username", "password1", "password2", "household", "payer_name"),
            },
        ),
    )


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "household", "sort_order")
    list_filter = ("household",)
    search_fields = ("name", "slug")
    ordering = ("household", "sort_order")


class PaymentInline(admin.TabularInline):
    model = Payment
    extra = 0
    fields = ("due_date", "amount", "currency", "status", "paid_date", "auto_marked")
    ordering = ("-due_date",)
    show_change_link = True


@admin.register(Item)
class ItemAdmin(admin.ModelAdmin):
    list_display = (
        "name", "type", "status", "amount", "currency", "paid_by", "next_date", "category",
    )
    list_filter = ("status", "type", "currency", "paid_by", "auto_pay", "category")
    search_fields = ("name", "provider", "notes", "source")
    date_hierarchy = "next_date"
    autocomplete_fields = ("category",)
    inlines = [PaymentInline]
    readonly_fields = ("created_at", "updated_at")


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ("item", "due_date", "amount", "currency", "status", "paid_date", "auto_marked")
    list_filter = ("status", "currency", "auto_marked")
    search_fields = ("item__name",)
    date_hierarchy = "due_date"
    readonly_fields = ("created_at", "updated_at")
