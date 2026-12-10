from django.contrib import admin

from .models import AutomationRule, AutomationRun


@admin.register(AutomationRule)
class AutomationRuleAdmin(admin.ModelAdmin):
    list_display = ["name", "trigger_type", "is_active", "updated_at"]
    list_filter = ["trigger_type", "is_active"]


@admin.register(AutomationRun)
class AutomationRunAdmin(admin.ModelAdmin):
    list_display = ["created_at", "rule", "status", "attempts"]
    list_filter = ["status", "rule"]
    readonly_fields = [f.name for f in AutomationRun._meta.fields]
