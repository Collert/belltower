from django.contrib import admin

from .models import Jingle, Pager, QuietPeriod


class QuietPeriodInline(admin.TabularInline):
    model = QuietPeriod
    extra = 0


@admin.register(Pager)
class PagerAdmin(admin.ModelAdmin):
    list_display = ['name', 'slug', 'follow', 'last_seen_at']
    inlines = [QuietPeriodInline]


@admin.register(Jingle)
class JingleAdmin(admin.ModelAdmin):
    list_display = ['name', 'bpm', 'is_default']
